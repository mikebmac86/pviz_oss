# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

"""
Rust parser engine using rustparser_cli.

Uses syn crate via CLI for accurate parsing, following Java's javaparser_cli pattern.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import List, Optional

from analyzer.helper_resolution import RUST_HELPER, HelperResolution, record_executed, resolve_helper

from .models import (
    RustParsedFile,
    RustUseStatement,
    RustModDeclaration,
    RustFunction,
    RustStruct,
    RustEnum,
    RustTrait,
    RustImpl,
    RustParam,
    RustField,
    RustVariant,
    RustCallSite,
    RustProducerHint,
    RustReceiverBindRef,
    RustAttribute,
    RustConst,
    RustStatic,
)


def _attrs_from_raw(raw_attrs: Optional[list]) -> List[RustAttribute]:
    """Normalize the CLI's raw `quote!`-rendered attribute strings (e.g.
    "# [no_mangle]", "# [get (\"/path\")]") into RustAttribute records whose
    `.name` is the bare leading path segment ("no_mangle", "get") a
    runtime-hook policy table can match against. Best-effort only: an
    attribute text that doesn't match the expected "# [ident ...]" shape is
    kept with its stripped raw text as `.name` rather than dropped, so
    PVIZ-050 policy lookups see "unrecognized" instead of silently losing
    the declaration's attribute evidence."""
    out: List[RustAttribute] = []
    for raw in raw_attrs or []:
        text = str(raw or "").strip()
        if not text:
            continue
        inner = text
        if inner.startswith("#"):
            inner = inner[1:].strip()
        inner = inner.strip("![] ")
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*(?:\s*::\s*[A-Za-z_][A-Za-z0-9_]*)*)", inner)
        name = m.group(1).replace(" ", "") if m else inner
        out.append(RustAttribute(name=name or inner, tokens=text))
    return out


def _fn_scope_from_raw(data) -> Optional[str]:
    """PVIZ-174 (PASS-57): enclosing body label, only for in_fn items."""
    if not bool(data.get("in_fn", False)):
        return None
    raw = data.get("fn_scope")
    return (str(raw).strip() or None) if raw is not None else None


def _item_scope_kwargs(data, *, lexical: bool) -> dict:
    """PVIZ-173/174 (PASS-57): `in_fn`/`fn_scope` (+ `lexical_module_path`
    for structs/enums/functions; absent from older binaries -> scope
    unknown) for one parsed item."""
    out = {"in_fn": bool(data.get("in_fn", False)), "fn_scope": _fn_scope_from_raw(data)}
    if lexical:
        out["lexical_module_path"] = _lexical_scope_from_raw(data.get("lexical_module_path", ()))
        out["lexical_scope_known"] = "lexical_module_path" in data
    return out


def _lexical_scope_from_raw(raw_scope) -> tuple:
    """Normalize an emitted `lexical_module_path` (list or `a::b` string)."""
    if isinstance(raw_scope, str):
        return tuple(part.strip() for part in raw_scope.split("::") if part and part.strip())
    if isinstance(raw_scope, (list, tuple)):
        return tuple(str(part).strip() for part in raw_scope if str(part).strip())
    return ()


def _param_from_dict(data: dict) -> RustParam:
    pat = str(data.get("pat") or "").strip() or None
    ty = str(data.get("ty") or "").strip() or None
    raw = f"{pat}: {ty}" if pat and ty else (pat or ty or "")
    return RustParam(raw=raw, name=pat, ty=ty)


def _field_from_dict(data: dict) -> RustField:
    name = data.get("name")
    name = str(name).strip() if name is not None else None
    ty = str(data.get("ty") or "").strip() or None
    return RustField(name=name or None, ty=ty)


def _variant_from_dict(data: dict) -> RustVariant:
    name = str(data.get("name") or "").strip()
    fields_raw = data.get("fields", []) or []
    fields = [_field_from_dict(f) for f in fields_raw if isinstance(f, dict)]
    return RustVariant(name=name, fields=fields)


class RustParser:
    """
    Rust parser using rustparser_cli (similar to javaparser_cli).
    
    Uses syn crate via CLI for accurate parsing.
    """
    
    def __init__(self, cli_path: Optional[Path] = None):
        """
        Initialize parser with path to rustparser_cli executable.

        Args:
            cli_path: Path to rustparser_cli binary (explicit configuration).
                If None, the trusted resolver (PVIZ-105/106/107) is used:
                PVIZ_RUSTPARSER_BIN (then the legacy PVIZ_RUSTPARSER_CLI /
                PVIZ_RUSTPARSER_CLI_PATH / RUSTPARSER_CLI aliases), then the
                analyzer-relative target/release|debug build, then PATH only
                with PVIZ_HELPER_ALLOW_PATH=1. A set-but-missing override is
                unavailable; it never falls through to another rustparser_cli.
        """
        self.resolution: HelperResolution = resolve_helper(RUST_HELPER, cli_path)
        self.cli_path: Optional[Path] = self.resolution.path
        self.unavailable_reason: Optional[str] = (
            None if self.resolution.available else self.resolution.reason
        )

    def is_available(self) -> bool:
        """Check if rustparser_cli is available."""
        return self.cli_path is not None and self.cli_path.exists()
    
    def parse_file(
        self,
        file_path: Path,
        content: Optional[str] = None,
        repo_root: Optional[Path] = None,
    ) -> RustParsedFile:
        """
        Parse a single Rust file using rustparser_cli.

        `repo_root` (the scan root) is passed to the helper as PVIZ_REPO_ROOT
        so module paths of files outside `src/` are derived from the scan-
        root-relative path, never the checkout location (PVIZ-125). Without
        it the helper falls back to the process environment / cwd.

        Returns RustParsedFile with ok=True/False and extracted symbols.
        """
        if not self.is_available():
            return RustParsedFile(
                file_path=file_path,
                ok=False,
                parse_status="no_cli",
                error=(
                    "rustparser_cli not available"
                    if not self.unavailable_reason
                    else f"rustparser_cli not available: {self.unavailable_reason}"
                )
            )
        
        try:
            # Call rustparser_cli with file path
            # Expected output: JSON with AST data
            env = None
            if repo_root is not None and str(repo_root).strip():
                env = dict(os.environ)
                env["PVIZ_REPO_ROOT"] = str(repo_root)
            result = subprocess.run(
                [str(self.cli_path), str(file_path)],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="strict",
                timeout=30,
                check=False,
            )
            
            if result.returncode != 0:
                return RustParsedFile(
                    file_path=file_path,
                    ok=False,
                    parse_status="cli_error",
                    error=result.stderr[:200] if result.stderr else "unknown error"
                )
            
            # Parse JSON output
            try:
                data = json.loads(result.stdout)
            except json.JSONDecodeError as e:
                swallowed("analyzer/rust/rust_parse/engine:parse_file", e)
                return RustParsedFile(
                    file_path=file_path,
                    ok=False,
                    parse_status="json_error",
                    error=f"Failed to parse JSON: {e}"
                )
            
            # The helper ran and produced well-formed output (engine status
            # reports this exact helper; in a worker process the record stays
            # local and the bucket records the shared resolution instead).
            record_executed(self.resolution)

            # Convert JSON to RustParsedFile
            return self._json_to_parsed_file(file_path, data)
            
        except subprocess.TimeoutExpired as _exc:
            swallowed("analyzer/rust/rust_parse/engine:parse_file", _exc)
            return RustParsedFile(
                file_path=file_path,
                ok=False,
                parse_status="timeout",
                error="Parse timeout after 30s"
            )
        except Exception as e:
            swallowed("analyzer/rust/rust_parse/engine:parse_file", e)
            return RustParsedFile(
                file_path=file_path,
                ok=False,
                parse_status="exception",
                error=str(e)[:200]
            )
    
    def _json_to_parsed_file(self, file_path: Path, data: dict) -> RustParsedFile:
        """Convert JSON output from CLI to RustParsedFile."""
        result = RustParsedFile(
            file_path=file_path,
            ok=data.get("ok", False),
            parse_status=data.get("parse_status", "unknown"),
        )
        
        if not result.ok:
            result.error = data.get("error")
            return result
        
        # File type
        result.is_lib = data.get("is_lib", False)
        result.is_main = data.get("is_main", False)
        result.is_mod = data.get("is_mod", False)
        result.has_macro_use = data.get("has_macro_use", False)
        
        # Module path
        result.module_path = data.get("module_path")
        # Phase 7: string constants, for URLs built from them
        result.string_consts = [dict(x) for x in data.get("string_consts", []) or []
                                if isinstance(x, dict) and x.get("name") and isinstance(x.get("value"), str)]
        # `const SHERLOCK: &'static str` / `static CONFIG: Cfg`: name and written type (the call graph types a
        # CONST / STATIC receiver by it)
        result.consts = [
            RustConst(name=str(x["name"]), ty=str(x.get("ty") or "") or None)
            for x in data.get("consts", []) or [] if isinstance(x, dict) and x.get("name")
        ]
        result.statics = [
            RustStatic(name=str(x["name"]), ty=str(x.get("ty") or "") or None, is_mut=bool(x.get("is_mut")))
            for x in data.get("statics", []) or [] if isinstance(x, dict) and x.get("name")
        ]

        # Use statements
        #
        # `lexical_module_path` and `lexical_scope_known` are emitted by newer
        # rustparser_cli binaries. Preserve them verbatim enough for FolderIndex
        # to resolve self:: / super:: imports against the individual use site's
        # inline-module context.
        #
        # Older binaries do not emit the fields. In that case scope remains
        # unknown rather than being assumed to be file scope.
        for use_data in data.get("use_statements", []):
            if not isinstance(use_data, dict):
                continue

            raw_scope = use_data.get("lexical_module_path", ())
            if isinstance(raw_scope, str):
                lexical_module_path = tuple(
                    part.strip()
                    for part in raw_scope.split("::")
                    if part and part.strip()
                )
            elif isinstance(raw_scope, (list, tuple)):
                lexical_module_path = tuple(
                    str(part).strip()
                    for part in raw_scope
                    if str(part).strip()
                )
            else:
                lexical_module_path = ()

            result.use_statements.append(RustUseStatement(
                path=use_data["path"],
                alias=use_data.get("alias"),
                is_glob=bool(use_data.get("is_glob", False)),
                is_pub=bool(use_data.get("is_pub", False)),
                lexical_module_path=lexical_module_path,
                lexical_scope_known=bool(use_data.get("lexical_scope_known", False)),
                in_fn=bool(use_data.get("in_fn", False)),
                fn_scope=_fn_scope_from_raw(use_data),
            ))
        
        # Mod declarations
        for mod_data in data.get("mod_declarations", []):
            result.mod_declarations.append(RustModDeclaration(
                name=mod_data["name"],
                is_pub=mod_data.get("is_pub", False),
                is_inline=mod_data.get("is_inline", False),
            ))
        
        # Functions
        for fn_data in data.get("functions", []):
            params_raw = fn_data.get("params", []) or []
            params_rich = [_param_from_dict(p) for p in params_raw if isinstance(p, dict)]
            result.functions.append(RustFunction(
                name=fn_data["name"],
                is_pub=fn_data.get("is_pub", False),
                is_async=fn_data.get("is_async", False),
                params=[p.raw for p in params_rich],
                params_rich=params_rich,
                return_type=fn_data.get("return_type"),
                generics=fn_data.get("generics"),
                where_clause=fn_data.get("where_clause"),
                attrs=_attrs_from_raw(fn_data.get("attrs")),
                **_item_scope_kwargs(fn_data, lexical=True),
            ))

        # Structs
        for struct_data in data.get("structs", []):
            fields_raw = struct_data.get("fields", []) or []
            fields_rich = [_field_from_dict(f) for f in fields_raw if isinstance(f, dict)]
            result.structs.append(RustStruct(
                name=struct_data["name"],
                is_pub=struct_data.get("is_pub", False),
                fields=[f.name for f in fields_rich if f.name],
                fields_rich=fields_rich,
                derives=list(struct_data.get("derives") or []),
                generics=struct_data.get("generics"),
                **_item_scope_kwargs(struct_data, lexical=True),
            ))

        # Enums
        for enum_data in data.get("enums", []):
            variants_raw = enum_data.get("variants", []) or []
            variants_rich = [_variant_from_dict(v) for v in variants_raw if isinstance(v, dict)]
            result.enums.append(RustEnum(
                name=enum_data["name"],
                is_pub=enum_data.get("is_pub", False),
                variants=[v.name for v in variants_rich if v.name],
                variants_rich=variants_rich,
                derives=list(enum_data.get("derives") or []),
                generics=enum_data.get("generics"),
                **_item_scope_kwargs(enum_data, lexical=True),
            ))

        # Traits
        for trait_data in data.get("traits", []):
            methods_raw = trait_data.get("methods", []) or []
            method_names = [
                str(m.get("name") or "").strip()
                for m in methods_raw
                if isinstance(m, dict) and str(m.get("name") or "").strip()
            ]
            result.traits.append(RustTrait(
                name=trait_data["name"],
                is_pub=trait_data.get("is_pub", False),
                is_unsafe=bool(trait_data.get("is_unsafe", False)),
                methods=method_names,
                supertraits=list(trait_data.get("supertraits") or []),
                # PVIZ-222 (PASS-83): default-bodied methods.
                default_methods=[
                    str(m.get("name") or "").strip()
                    for m in methods_raw
                    if isinstance(m, dict) and m.get("has_default") and str(m.get("name") or "").strip()
                ],
                # PVIZ-062 (PASS-35): absent from older binaries -> scope unknown.
                lexical_module_path=_lexical_scope_from_raw(trait_data.get("lexical_module_path", ())),
                lexical_scope_known="lexical_module_path" in trait_data,
                **_item_scope_kwargs(trait_data, lexical=False),
            ))

        # Impls
        for impl_data in data.get("impls", []):
            methods_raw = impl_data.get("methods", []) or []
            method_names: List[str] = []
            methods_rich: List[RustFunction] = []
            for m in methods_raw:
                if not isinstance(m, dict):
                    continue
                nm = str(m.get("name") or "").strip()
                if not nm:
                    continue
                method_names.append(nm)
                # PVIZ-050 (PASS-17): methods_rich was previously never
                # populated for impl/trait methods (only free-standing
                # top-level functions were), so impl method attribute
                # evidence was unreachable end to end even after the CLI
                # started emitting it. is_pub/sig carry real parser facts;
                # is_async etc are not emitted for impl methods today and
                # default conservatively to "unknown" (False). PVIZ-188
                # (PASS-73): params (receiver as `self`), return type and the
                # method's own generics are now emitted (absent from older
                # binaries -> empty/None).
                params_rich = [_param_from_dict(p) for p in (m.get("params") or []) if isinstance(p, dict)]
                methods_rich.append(RustFunction(
                    name=nm,
                    is_pub=bool(m.get("is_pub", False)),
                    params=[p.raw for p in params_rich],
                    params_rich=params_rich,
                    return_type=m.get("return_type"),
                    generics=m.get("generics"),
                    attrs=_attrs_from_raw(m.get("attrs")),
                ))
            result.impls.append(RustImpl(
                target=impl_data["target"],
                trait_name=impl_data.get("trait_name"),
                methods=method_names,
                methods_rich=methods_rich,
                is_unsafe=bool(impl_data.get("is_unsafe", False)),
                generics=impl_data.get("generics"),
                where_clause=impl_data.get("where_clause"),
                lexical_module_path=_lexical_scope_from_raw(impl_data.get("lexical_module_path", ())),
                lexical_scope_known="lexical_module_path" in impl_data,
                **_item_scope_kwargs(impl_data, lexical=False),
            ))

        # Call sites (PVIZ-005 PASS-7 / PVIZ-034)
        for call_data in data.get("calls", []):
            if not isinstance(call_data, dict):
                continue
            result.calls.append(RustCallSite(
                kind=str(call_data.get("kind") or ""),
                caller_name=str(call_data.get("caller_name") or ""),
                caller_owner=call_data.get("caller_owner"),
                callee_path=call_data.get("callee_path"),
                callee_value=call_data.get("callee_value"),
                method_name=call_data.get("method_name"),
                receiver=call_data.get("receiver"),
                line=call_data.get("line"),
                caller_scope=(str(call_data.get("caller_scope") or "").strip() or None),
                lexical_module_path=_lexical_scope_from_raw(call_data.get("lexical_module_path", ())),
                lexical_scope_known="lexical_module_path" in call_data,
                receiver_bounds=[str(b) for b in call_data.get("receiver_bounds") or () if str(b).strip()],
                receiver_param_type=(str(call_data.get("receiver_param_type") or "").strip() or None),
                caller_trait_default=bool(call_data.get("caller_trait_default", False)),
                qself_type=(str(call_data.get("qself_type") or "").strip() or None),
                qself_trait=(str(call_data.get("qself_trait") or "").strip() or None),
                generic_qualifier=bool(call_data.get("generic_qualifier", False)),
                qualifier_bounds=[str(b) for b in call_data.get("qualifier_bounds") or () if str(b).strip()],
                pos=(tuple(call_data["pos"]) if isinstance(call_data.get("pos"), list)
                     and len(call_data["pos"]) == 2 and call_data["pos"][0] else None),
                args=[a for a in call_data.get("args") or () if isinstance(a, dict)],
                args_total=int(call_data.get("args_total") or 0),
                recv_call=call_data.get("recv_call") if isinstance(call_data.get("recv_call"), dict) else None,
                recv_binding=(tuple(call_data["recv_binding"]) if isinstance(call_data.get("recv_binding"), list)
                              and len(call_data["recv_binding"]) == 2 else None),
            ))

        # PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
        for hint_data in data.get("producer_hints", []):
            if not isinstance(hint_data, dict):
                continue
            func_name = str(hint_data.get("func_name") or "")
            type_simple = str(hint_data.get("type_simple") or "")
            evidence_kind = str(hint_data.get("evidence_kind") or "")
            # PVIZ-207 (PASS-75): producer_chain hints carry value sites.
            value_sites = []
            for site in hint_data.get("value_sites") or []:
                if not isinstance(site, dict):
                    continue
                kind = str(site.get("kind") or "")
                text = str((site.get("type_simple") if kind == "new" else site.get("callee_path")) or "")
                if kind in ("new", "call") and text:
                    value_sites.append({"kind": kind, ("type_simple" if kind == "new" else "callee_path"): text})
            if not func_name or not (type_simple or (evidence_kind == "producer_chain" and value_sites)):
                continue
            result.producer_hints.append(RustProducerHint(
                func_name=func_name,
                caller_owner=hint_data.get("caller_owner"),
                type_simple=type_simple,
                evidence_kind=evidence_kind,
                value_sites=value_sites,
                caller_scope=(str(hint_data.get("caller_scope") or "").strip() or None),
                trait_default=bool(hint_data.get("trait_default")),
            ))

        # PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
        for bind_data in data.get("receiver_binds", []):
            if not isinstance(bind_data, dict):
                continue
            receiver_name = str(bind_data.get("receiver_name") or "")
            method = str(bind_data.get("method") or "")
            producer_callee_path = str(bind_data.get("producer_callee_path") or "")
            if not receiver_name or not method or not producer_callee_path:
                continue
            result.receiver_binds.append(RustReceiverBindRef(
                caller_name=str(bind_data.get("caller_name") or ""),
                caller_owner=bind_data.get("caller_owner"),
                line=bind_data.get("line"),
                receiver_name=receiver_name,
                method=method,
                producer_callee_path=producer_callee_path,
            ))

        return result


# ---------------------------------------------------------------------------
# Helper functions (similar to Java's extract_* functions)
# ---------------------------------------------------------------------------

def extract_module_path(parsed: RustParsedFile) -> Optional[str]:
    """Extract module path from parsed file."""
    return parsed.module_path


def extract_use_statements(parsed: RustParsedFile) -> list[RustUseStatement]:
    """Extract use statements from parsed file."""
    return parsed.use_statements


def extract_declared_types(parsed: RustParsedFile) -> list[str]:
    """
    Extract all declared type names (structs, enums, traits).
    
    Similar to Java's extract_declared_types.
    """
    types = []
    types.extend([s.name for s in parsed.structs])
    types.extend([e.name for e in parsed.enums])
    types.extend([t.name for t in parsed.traits])
    return types


def extract_public_items(parsed: RustParsedFile) -> list[str]:
    """
    Extract public API surface (pub items).
    
    Similar to Java's public exports extraction.
    """
    public = []
    public.extend([s.name for s in parsed.structs if s.is_pub])
    public.extend([e.name for e in parsed.enums if e.is_pub])
    public.extend([t.name for t in parsed.traits if t.is_pub])
    public.extend([f.name for f in parsed.functions if f.is_pub])
    return public


def parse_rust_file(
    file_path: Path,
    cli_path: Optional[Path] = None,
    repo_root: Optional[Path] = None,
) -> RustParsedFile:
    """
    Convenience function to parse a single Rust file.
    
    Similar to parse_java_file() in Java analyzer.
    
    Args:
        file_path: Path to .rs file
        cli_path: Optional path to rustparser_cli binary
    
    Returns:
        RustParsedFile with parsed symbols
    """
    parser = RustParser(cli_path=cli_path)
    return parser.parse_file(file_path, repo_root=repo_root)