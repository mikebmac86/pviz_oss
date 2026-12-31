# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/idl.py
"""
Declared schemas, IDL ingestion and generated-file detection (FW-26 / FW-25,
campaign PVIZ-FRAMEWORK-20261020, pass F06).

Inputs are NON-CODE files of the scan root, read in-process, bounded
(MAX_SCHEMA_FILES files of at most MAX_SCHEMA_BYTES each, vendored /
dependency / build directories pruned), parsed with the offline
tree-sitter-language-pack grammars (`proto`, `prisma`):

  .proto      package, options (go_package, java_package, ...), services ->
              rpc methods (input / output message, client / server
              streaming, `google.api.http` rule verb + path when literal).
              Identity: service `<proto rel>#<package>.<Service>`, method
              `<proto rel>#<package>.<Service>.<Method>` (IDL declaration
              ids, not call-graph nodes). IDL_SERVICE declarations carry the
              methods; RPC adapters bind implementations to them
              (RPC_IMPLEMENTATION registrations + RPC_IMPLEMENTS relations
              impl method -> IDL method).
  .prisma     generator blocks (provider, output), models (fields, list /
              optional, `@relation(fields, references)`, `@@map`), enums.
  .api        go-zero API files: `service <name> { @handler H  get /path }`
              (bounded line grammar: handler name, verb, path).

Generated files are recognised by their generator header only (the Go
convention `// Code generated <by gen>. DO NOT EDIT.`, prost / tonic
`@generated`, TanStack Router's route-tree banner, `@Generated("dagger..")`
is read from annotation facts by the JVM adapter). A recognised generated
file is a GENERATED_FILE declaration {generator, generator_family,
source?, link_status}: EXACT when an adapter linked it to its source
declaration (an IDL service, a Wire injector, a route tree), UNRESOLVED
`generator_unlinked` otherwise (a DO-NOT-EDIT header alone links nothing).
A source declaration whose generated twin is not in the tree is an
UNRESOLVED `generated_absent` diagnostics row, never an edge.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

MAX_SCHEMA_BYTES = 1_000_000
MAX_SCHEMA_FILES = 2000
HEADER_LINES = 40
_PRUNE = {"node_modules", "vendor", "third_party", "target", "build", "dist", "out", ".git", ".hg", ".svn",
          "__pycache__", ".venv", "venv", ".gradle", ".idea", ".next", ".nuxt", ".svelte-kit", "bin", "obj"}


def find_files(root: Path, suffixes: Sequence[str], *, names: Sequence[str] = ()) -> List[str]:
    """Repo-relative posix paths of files with one of `suffixes` (or an exact
    basename in `names`), sorted, bounded, pruned."""
    out: List[str] = []
    root = Path(root)
    if not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _PRUNE and not d.startswith("."))
        for fn in sorted(filenames):
            if fn.endswith(tuple(suffixes)) or fn in names:
                p = Path(dirpath) / fn
                try:
                    if p.stat().st_size > MAX_SCHEMA_BYTES:
                        continue
                except OSError as _exc:
                    swallowed("analyzer/framework/idl:find_files", _exc)
                    continue
                out.append(p.relative_to(root).as_posix())
                if len(out) >= MAX_SCHEMA_FILES:
                    return sorted(out)
    return sorted(out)


def read_text(root: Path, rel: str) -> Optional[str]:
    try:
        data = (Path(root) / rel).read_bytes()
    except Exception as _exc:
        swallowed("analyzer/framework/idl:read_text", _exc)
        return None
    if len(data) > MAX_SCHEMA_BYTES:
        return None
    return data.decode("utf-8", errors="replace")


def _parser(grammar: str) -> Any:
    try:
        from tree_sitter_language_pack import get_parser  # type: ignore

        return get_parser(grammar)
    except Exception:
        return None


class _Tree:
    def __init__(self, text: str, grammar: str) -> None:
        self.text = text
        self.data = text.encode("utf-8")
        p = _parser(grammar)
        self.root = p.parse(text).root_node() if p is not None else None

    def t(self, n: Any) -> str:
        return self.data[n.start_byte():n.end_byte()].decode("utf-8", errors="replace")

    @staticmethod
    def kids(n: Any) -> List[Any]:
        return [n.child(i) for i in range(n.child_count())]

    def first(self, n: Any, kind: str) -> Optional[Any]:
        return next((c for c in self.kids(n) if c.kind() == kind), None)

    @staticmethod
    def line(n: Any) -> int:
        return int(n.start_position().row) + 1


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


# ---------------------------------------------------------------------------
# .proto
# ---------------------------------------------------------------------------

def parse_proto(text: str) -> Optional[Dict[str, Any]]:
    tr = _Tree(text, "proto")
    if tr.root is None:
        return None
    out: Dict[str, Any] = {"package": "", "options": {}, "services": [], "messages": [], "imports": []}
    for n in tr.kids(tr.root):
        k = n.kind()
        if k == "package":
            fi = tr.first(n, "full_ident")
            out["package"] = tr.t(fi) if fi is not None else ""
        elif k == "option":
            name = tr.first(n, "identifier") or tr.first(n, "full_ident")
            const = tr.first(n, "constant")
            if name is not None and const is not None:
                out["options"][tr.t(name)] = _unquote(tr.t(const))
        elif k == "import":
            s = tr.first(n, "string")
            if s is not None:
                out["imports"].append(_unquote(tr.t(s)))
        elif k == "message":
            nm = tr.first(n, "message_name")
            if nm is not None:
                out["messages"].append(tr.t(nm))
        elif k == "service":
            nm = tr.first(n, "service_name")
            if nm is None:
                continue
            svc: Dict[str, Any] = {"name": tr.t(nm), "line": tr.line(n), "methods": []}
            for r in tr.kids(n):
                if r.kind() != "rpc":
                    continue
                rn = tr.first(r, "rpc_name")
                if rn is None:
                    continue
                kids = tr.kids(r)
                types: List[Tuple[str, bool]] = []
                stream = False
                for c in kids:
                    if c.kind() == "stream":
                        stream = True
                    elif c.kind() == "message_or_enum_type":
                        types.append((tr.t(c).lstrip("."), stream))
                        stream = False
                m: Dict[str, Any] = {"name": tr.t(rn), "line": tr.line(r)}
                if len(types) == 2:
                    m["input"], m["client_streaming"] = types[0]
                    m["output"], m["server_streaming"] = types[1]
                http = _http_rule(tr, r)
                if http:
                    m["http"] = http
                svc["methods"].append(m)
            out["services"].append(svc)
    return out


_HTTP_VERBS = ("get", "post", "put", "delete", "patch")


def _http_rule(tr: _Tree, rpc: Any) -> Optional[Dict[str, Any]]:
    for opt in tr.kids(rpc):
        if opt.kind() != "option":
            continue
        fi = tr.first(opt, "full_ident")
        if fi is None or tr.t(fi) != "google.api.http":
            continue
        const = tr.first(opt, "constant")
        blk = tr.first(const, "block_lit") if const is not None else None
        if blk is None:
            return {"path_status": ff.UNRESOLVED}
        kids = tr.kids(blk)
        for i, c in enumerate(kids):
            if c.kind() == "identifier" and tr.t(c) in _HTTP_VERBS:
                val = next((x for x in kids[i + 1:i + 4] if x.kind() == "constant"), None)
                s = tr.first(val, "string") if val is not None else None
                if s is not None:
                    return {"method": tr.t(c).upper(), "path": _unquote(tr.t(s)), "path_status": ff.EXACT}
                return {"method": tr.t(c).upper(), "path_status": ff.UNRESOLVED}
        return {"path_status": ff.UNRESOLVED}
    return None


def service_id(rel: str, package: str, service: str) -> str:
    return f"{rel}#{package + '.' if package else ''}{service}"


def method_id(rel: str, package: str, service: str, method: str) -> str:
    return f"{service_id(rel, package, service)}.{method}"


class ProtoIndex:
    """Every .proto of the scan root, parsed once."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.files: Dict[str, Dict[str, Any]] = {}
        self.parse_errors: List[str] = []
        for rel in find_files(self.root, (".proto",)):
            text = read_text(self.root, rel)
            parsed = parse_proto(text) if text is not None else None
            if parsed is None:
                self.parse_errors.append(rel)
                continue
            self.files[rel] = parsed

    def services(self) -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
        """[(proto rel, parsed file, service)] sorted."""
        return [(rel, p, s) for rel, p in sorted(self.files.items()) for s in p["services"]]

    def by_go_package(self) -> Dict[str, List[Tuple[str, Dict[str, Any]]]]:
        out: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
        for rel, p in sorted(self.files.items()):
            gp = str(p["options"].get("go_package") or "").split(";", 1)[0].strip()
            if gp:
                out.setdefault(gp, []).append((rel, p))
        return out

    def by_package(self) -> Dict[str, List[Tuple[str, Dict[str, Any]]]]:
        out: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
        for rel, p in sorted(self.files.items()):
            out.setdefault(str(p["package"]), []).append((rel, p))
        return out

    def declarations(self, framework: str, language: str, only: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        keep = set(only) if only is not None else None
        out: List[Dict[str, Any]] = []
        for rel, p, s in self.services():
            sid = service_id(rel, p["package"], s["name"])
            if keep is not None and sid not in keep:
                continue
            out.append({
                "kind": "IDL_SERVICE", "framework": framework, "language": language, "symbol": sid,
                "status": ff.EXACT,
                "attributes": {"idl": "protobuf", "package": p["package"], "service": s["name"],
                               "methods": [{k: v for k, v in {
                                   "name": m["name"], "id": method_id(rel, p["package"], s["name"], m["name"]),
                                   "input": m.get("input"), "output": m.get("output"),
                                   "client_streaming": m.get("client_streaming") or None,
                                   "server_streaming": m.get("server_streaming") or None,
                                   "http": m.get("http")}.items() if v is not None} for m in s["methods"]],
                               "options": {k: v for k, v in sorted(p["options"].items())
                                           if k in ("go_package", "java_package", "java_outer_classname",
                                                    "java_multiple_files", "csharp_namespace")}},
                "evidence": {"file": rel, "line": s["line"], "marker": "proto:service", "rule": "idl.proto",
                             "adapter": "idl@1"},
            })
        return out


# ---------------------------------------------------------------------------
# .prisma
# ---------------------------------------------------------------------------

def parse_prisma(text: str) -> Optional[Dict[str, Any]]:
    tr = _Tree(text, "prisma")
    if tr.root is None:
        return None
    out: Dict[str, Any] = {"generators": [], "datasources": [], "models": [], "enums": []}
    for n in tr.kids(tr.root):
        k = n.kind()
        if k == "key_value_block":
            kind = tr.t(tr.kids(n)[0]) if n.child_count() else ""
            nm = tr.first(n, "identifier")
            entries: Dict[str, Any] = {}
            for kv in tr.kids(n):
                if kv.kind() != "key_value":
                    continue
                key = tr.first(kv, "key")
                val = tr.first(kv, "value")
                if key is None or val is None:
                    continue
                s = tr.first(val, "string")
                entries[tr.t(key).strip()] = _unquote(tr.t(s)) if s is not None else {"expr": tr.t(val)}
            row = {"name": tr.t(nm) if nm is not None else "", "line": tr.line(n), "entries": entries}
            if kind == "generator":
                out["generators"].append(row)
            elif kind == "datasource":
                out["datasources"].append(row)
        elif k == "model_block":
            nm = tr.first(n, "identifier")
            if nm is None:
                continue
            model: Dict[str, Any] = {"name": tr.t(nm), "line": tr.line(n), "fields": [], "map": None}
            for c in tr.kids(n):
                if c.kind() == "model_field":
                    model["fields"].append(_prisma_field(tr, c))
                elif c.kind() == "model_multi_attribute":
                    spec = tr.first(c, "attribute_specifier")
                    if spec is not None and tr.t(spec).strip() == "map":
                        s = tr.first(c, "string")
                        model["map"] = _unquote(tr.t(s)) if s is not None else None
                        model["map_status"] = ff.EXACT if s is not None else ff.UNRESOLVED
            out["models"].append(model)
        elif k == "enum_block":
            nm = tr.first(n, "identifier")
            if nm is not None:
                out["enums"].append(tr.t(nm))
    return out


def _prisma_field(tr: _Tree, n: Any) -> Dict[str, Any]:
    nm = tr.first(n, "identifier")
    ft = tr.first(n, "field_type")
    f: Dict[str, Any] = {"name": tr.t(nm) if nm is not None else "", "line": tr.line(n), "list": False,
                         "optional": False}
    if ft is not None:
        cur = ft
        for _ in range(4):
            kids = [c for c in tr.kids(cur) if c.is_named()]
            if not kids:
                break
            c = kids[0]
            if c.kind() == "array_type":
                f["list"] = True
            elif c.kind() == "nullable_type":
                f["optional"] = True
            elif c.kind() in ("identifier", "prisma_type"):
                f["type"] = tr.t(c)
                f["scalar"] = c.kind() == "prisma_type"
                break
            cur = c
        if "type" not in f:
            f["type"] = tr.t(ft).rstrip("[]?")
    for a in tr.kids(n):
        if a.kind() != "model_single_attribute":
            continue
        spec = tr.first(a, "attribute_specifier")
        name = tr.t(spec).strip() if spec is not None else ""
        f.setdefault("attributes", []).append(name)
        if name == "relation":
            rel: Dict[str, Any] = {}
            kids = tr.kids(a)
            key = None
            for c in kids:
                if c.kind() == "identifier" and key is None and c is not None:
                    key = tr.t(c)
                    rel.setdefault(key, [])
                    continue
                if c.kind() == "identifier" and key is not None:
                    rel[key].append(tr.t(c))
                elif c.kind() == "string":
                    rel["name"] = _unquote(tr.t(c))
                elif c.kind() == ",":
                    key = None
            f["relation"] = {k: v for k, v in rel.items() if k in ("fields", "references", "name")}
    return f


# ---------------------------------------------------------------------------
# go-zero .api (bounded line grammar)
# ---------------------------------------------------------------------------

_API_SERVICE = re.compile(r"^\s*service\s+([\w-]+)\s*\{")
_API_HANDLER = re.compile(r"^\s*@handler\s+(\w+)")
_API_ROUTE = re.compile(r"^\s*(get|post|put|delete|patch|head|options)\s+(\S+)", re.I)


def parse_goctl_api(text: str) -> List[Dict[str, Any]]:
    services: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    handler: Optional[str] = None
    for i, line in enumerate(text.splitlines(), 1):
        m = _API_SERVICE.match(line)
        if m:
            cur = {"name": m.group(1), "line": i, "routes": []}
            services.append(cur)
            handler = None
            continue
        if cur is None:
            continue
        if line.strip().startswith("}"):
            cur, handler = None, None
            continue
        h = _API_HANDLER.match(line)
        if h:
            handler = h.group(1)
            continue
        r = _API_ROUTE.match(line)
        if r and handler:
            cur["routes"].append({"handler": handler, "method": r.group(1).upper(), "path": r.group(2), "line": i})
            handler = None
    return services


# ---------------------------------------------------------------------------
# generated files
# ---------------------------------------------------------------------------

_GO_GENERATED = re.compile(r"^//\s*Code generated (?:by )?(?P<gen>.*?)\.? DO NOT EDIT\.\s*$")
_SOURCE = re.compile(r"^//\s*source:\s*(?P<src>\S+)")
_RUST_GENERATED = re.compile(r"@generated by (?P<gen>[\w-]+)")
_TANSTACK = re.compile(r"(?:auto-generated|automatically generated) by TanStack Router", re.I)
_DIESEL_CLI = re.compile(r"@generated automatically by Diesel CLI")

# generator token prefix -> family
GENERATOR_FAMILIES = (
    ("protoc-gen-go-grpc", "protobuf"), ("protoc-gen-go-http", "protobuf"), ("protoc-gen-go", "protobuf"),
    ("protoc-gen-grpc-gateway", "protobuf"), ("prost-build", "protobuf"), ("tonic-build", "protobuf"),
    ("goctl", "goctl_api"), ("Wire", "wire"), ("wire", "wire"), ("TanStack Router", "tanstack_router"),
    ("dagger.internal.codegen", "dagger"), ("dagger.hilt", "hilt"), ("dagger", "dagger"),
    ("prisma-client", "prisma"), ("diesel_cli", "diesel"),
)


def generator_family(gen: Optional[str]) -> Optional[str]:
    g = (gen or "").strip()
    for prefix, fam in GENERATOR_FAMILIES:
        if g == prefix or g.startswith(prefix + " ") or g.startswith(prefix + ".") or g.startswith(prefix):
            return fam
    return None


def generated_header(text: str) -> Optional[Dict[str, Any]]:
    """{generator, generator_family, source?, marker} of a generated file's
    header (first HEADER_LINES lines), None when no generator header."""
    head = text[:8192].splitlines()[:HEADER_LINES]
    out: Optional[Dict[str, Any]] = None
    for line in head:
        s = line.strip()
        m = _GO_GENERATED.match(s)
        if m and out is None:
            gen = m.group("gen").strip() or None
            out = {"generator": gen, "marker": "go:code_generated"}
            continue
        if _DIESEL_CLI.search(s) and out is None:
            out = {"generator": "diesel_cli", "marker": "rust:@generated"}
            continue
        m = _RUST_GENERATED.search(s)
        if m and out is None:
            out = {"generator": m.group("gen"), "marker": "rust:@generated"}
            continue
        if _TANSTACK.search(s) and out is None:
            out = {"generator": "TanStack Router", "marker": "ts:tanstack_route_tree"}
            continue
        m = _SOURCE.match(s)
        if m and out is not None and "source" not in out:
            out["source"] = m.group("src")
        if s.startswith("package ") and out is not None:
            break
    if out is not None:
        out["generator_family"] = generator_family(out.get("generator"))
    return out


def generated_file_decl(*, framework: str, language: str, rel: str, header: Mapping[str, Any],
                        linked: Sequence[str] = (), adapter: str = "idl@1") -> Dict[str, Any]:
    attrs: Dict[str, Any] = {"generator": header.get("generator"), "generator_family": header.get("generator_family"),
                             "marker": header.get("marker")}
    if header.get("source"):
        attrs["source"] = header["source"]
    if linked:
        attrs["linked"] = sorted(set(linked))
        attrs["link_status"] = ff.EXACT
    else:
        attrs["link_status"] = ff.UNRESOLVED
        attrs["reason"] = "generator_unlinked"
    return {"kind": "GENERATED_FILE", "framework": framework, "language": language, "symbol": rel,
            "status": attrs["link_status"], "attributes": {k: v for k, v in attrs.items() if v is not None},
            "evidence": {"file": rel, "marker": str(header.get("marker")), "rule": "idl.generated_header",
                         "adapter": adapter}}


def generated_absent_row(*, framework: str, language: str, kind: str, raw: str, file: str, line: Optional[int],
                         rule: str, **extra: Any) -> Dict[str, Any]:
    row = {"framework": framework, "language": language, "kind": kind, "status": ff.UNRESOLVED,
           "reason": "generated_absent", "raw": raw,
           "site": {k: v for k, v in {"file": file, "line": line}.items() if v is not None}, "rule": rule}
    row.update({k: v for k, v in extra.items() if v is not None})
    return row
