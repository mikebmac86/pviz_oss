# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Set

from analyzer.ruby.ruby_canonical import ResolveResult, normalize_ruby_require_spec, resolve_ruby_require


class RequireEdge(NamedTuple):
    source: str          # rel_path of requiring file
    target: str          # rel_path of required file
    spec: str            # normalized require spec
    kind: str            # "require" | "require_relative" | "load"
    reason: str          # from ResolveResult


def _to_posix_rel(value: Any) -> str:
    return str(value or "").replace("\\", "/").strip("/")


def _stable_unique_paths(values: Iterable[Any]) -> List[str]:
    return sorted({_to_posix_rel(value) for value in values if _to_posix_rel(value)})


def _require_attr(require: Any, name: str, default: Any = None) -> Any:
    if isinstance(require, Mapping):
        return require.get(name, default)
    return getattr(require, name, default)


def build_require_edges(
    *,
    parsed_files: Mapping[str, Any],  # rel_path -> RubyParsedFile
    require_spec_to_files: Mapping[str, Sequence[str]],
    fq_decl_to_file: Mapping[str, str],
    fq_decl_to_files: Optional[Mapping[str, Sequence[str]]] = None,
) -> List[RequireEdge]:
    """
    Resolve fallback internal require edges from parsed Ruby files.

    The FolderIndex provider-index pass is authoritative. This helper exists only
    to preserve resolution cases implemented by ``resolve_ruby_require`` that are
    absent from that primary index. It therefore:
      - emits only resolver-confirmed internal targets;
      - skips dynamic or non-literal require forms;
      - normalizes paths/specs before deduplication;
      - passes exact declaration-candidate ownership through to the canonical
        resolver, so declaration-name fallback remains ambiguity-safe;
      - does not attempt provider ranking or external classification itself.
    """
    edges: List[RequireEdge] = []
    seen: Set[tuple[str, str, str, str]] = set()

    for rel_raw, parsed_file in (parsed_files or {}).items():
        source = _to_posix_rel(rel_raw)
        if not source:
            continue

        requires = _require_attr(parsed_file, "requires", ()) or ()
        for require in requires:
            if bool(_require_attr(require, "dynamic", False)):
                continue

            raw_spec = _require_attr(require, "spec")
            kind = str(_require_attr(require, "kind", "require") or "require").strip()
            spec = normalize_ruby_require_spec(str(raw_spec or ""))
            if not spec or not kind:
                continue

            results: List[ResolveResult] = resolve_ruby_require(
                spec=spec,
                kind=kind,
                require_spec_to_files=dict(require_spec_to_files or {}),
                fq_decl_to_file=dict(fq_decl_to_file or {}),
                fq_decl_to_files=(
                    dict(fq_decl_to_files)
                    if isinstance(fq_decl_to_files, Mapping)
                    else None
                ),
            )

            for result in results or ():
                if getattr(result, "kind", None) != "internal":
                    continue

                target = _to_posix_rel(getattr(result, "resolved", None))
                if not target or target == source:
                    continue

                resolved_spec = normalize_ruby_require_spec(
                    str(getattr(result, "spec", None) or spec)
                ) or spec
                edge_kind = kind
                key = (source, target, edge_kind, resolved_spec)
                if key in seen:
                    continue
                seen.add(key)

                edges.append(
                    RequireEdge(
                        source=source,
                        target=target,
                        spec=resolved_spec,
                        kind=edge_kind,
                        reason=str(getattr(result, "reason", "") or "ruby_require_resolved"),
                    )
                )

    return sorted(
        edges,
        key=lambda edge: (edge.source, edge.target, edge.kind, edge.spec),
    )


def build_require_spec_to_files(require_index: Any) -> Dict[str, List[str]]:
    """
    Normalize the extractor's ``requires.by_provider`` index.

    Despite its historical name, this returns ``require spec -> provider files``.
    The FolderIndex primary path consumes the same relation separately as
    ``require_spec_to_provider_files``; this helper preserves the legacy fallback
    resolver contract.
    """
    index = require_index if isinstance(require_index, Mapping) else {}
    by_provider = index.get("by_provider")
    if not isinstance(by_provider, Mapping):
        return {}

    out: Dict[str, List[str]] = {}
    for raw_spec, raw_files in by_provider.items():
        spec = normalize_ruby_require_spec(str(raw_spec or ""))
        if not spec:
            continue

        if isinstance(raw_files, str):
            files: Iterable[Any] = (raw_files,)
        elif isinstance(raw_files, (list, tuple, set, frozenset)):
            files = raw_files
        else:
            continue

        normalized = _stable_unique_paths(files)
        if normalized:
            out[spec] = normalized

    return dict(sorted(out.items()))
