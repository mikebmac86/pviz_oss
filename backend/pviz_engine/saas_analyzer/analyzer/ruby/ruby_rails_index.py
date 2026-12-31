# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from typing import Dict, Iterable, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from analyzer.ruby.parse_ruby.models import RubyAnalysis


class RailsEdge(NamedTuple):
    source_file: str         # rel_path of declaring file
    target_file: Optional[str]  # rel_path of associated file, if resolved
    edge_type: str           # "belongs_to" | "has_many" | "has_one" | etc.
    association_name: str    # the DSL name ("user", "posts", etc.)
    reason: str


class RailsAnnotation(NamedTuple):
    file: str
    annotation_type: str     # "rails_role" | "has_route" | "has_callback" | etc.
    value: str


def _stable_unique_paths(values: Iterable[object]) -> Tuple[str, ...]:
    return tuple(sorted({
        str(value).replace("\\", "/").strip("/")
        for value in values or ()
        if str(value).replace("\\", "/").strip("/")
    }))


def _unique_declaration_owner(
    *,
    candidate_class: Optional[str],
    fq_decl_to_file: Mapping[str, str],
    fq_decl_to_files: Optional[Mapping[str, Sequence[str]]] = None,
) -> Tuple[Optional[str], str]:
    """
    Resolve an exact internal declaration only when ownership is unambiguous.

    Ruby classes/modules may be reopened across files.  When the richer
    candidate map is available, an association edge is emitted only for one
    exact internal owner.  The legacy single-owner map is retained as a
    backward-compatible fallback for callers that have not yet built the
    multi-owner declaration index.
    """
    candidate = str(candidate_class or "").strip().lstrip(":")
    if not candidate:
        return None, "rails_association_unresolved"

    if isinstance(fq_decl_to_files, Mapping):
        candidates = _stable_unique_paths(fq_decl_to_files.get(candidate) or ())
        if len(candidates) == 1:
            return candidates[0], "rails_association_decl_exact"
        if len(candidates) > 1:
            return None, "rails_association_ambiguous_declaration"

    target = str(fq_decl_to_file.get(candidate) or "").replace("\\", "/").strip("/")
    if target:
        return target, "rails_association_decl_legacy"

    return None, "rails_association_unresolved"


def build_rails_edges(
    *,
    analysis: RubyAnalysis,
    fq_decl_to_file: Dict[str, str],
    fq_decl_to_files: Optional[Dict[str, List[str]]] = None,
    min_confidence: float = 0.0,   # kept for API compatibility; associations are structural
) -> List[RailsEdge]:
    """
    Project Rails ActiveRecord associations into cross-file edges.

    Resolution is deliberately conservative:
      - honor an explicit extractor-provided class_name when available;
      - otherwise infer a class from the association name;
      - emit a target only when the exact internal declaration owner is unique.

    Unresolved and ambiguous associations remain represented in the returned
    RailsEdge list with target_file=None so callers can preserve diagnostics
    without turning ambiguity into an arbitrary graph edge.
    """
    del min_confidence  # retained in the public API for compatibility

    edges: List[RailsEdge] = []
    seen: set[Tuple[str, str, str, Optional[str]]] = set()

    indexes = analysis.indexes or {}
    rails_index = indexes.get("rails") or {}
    associations_by_file: Dict[str, List[dict]] = rails_index.get("associations") or {}

    for source_file_raw, assoc_list in associations_by_file.items():
        source_file = str(source_file_raw).replace("\\", "/").strip("/")
        if not source_file:
            continue

        for assoc in assoc_list or ():
            if not isinstance(assoc, dict):
                continue

            kind = str(assoc.get("kind") or "").strip()
            name = str(assoc.get("name") or "").strip()
            if not kind or not name:
                continue

            explicit_class = assoc.get("class_name")
            candidate_class = (
                str(explicit_class).strip().lstrip(":")
                if isinstance(explicit_class, str) and explicit_class.strip()
                else _association_name_to_class(name)
            )

            target_file, reason = _unique_declaration_owner(
                candidate_class=candidate_class,
                fq_decl_to_file=fq_decl_to_file,
                fq_decl_to_files=fq_decl_to_files,
            )

            key = (source_file, kind, name, target_file)
            if key in seen:
                continue
            seen.add(key)

            edges.append(
                RailsEdge(
                    source_file=source_file,
                    target_file=target_file,
                    edge_type=kind,
                    association_name=name,
                    reason=reason,
                )
            )

    return sorted(
        edges,
        key=lambda edge: (
            edge.source_file,
            edge.edge_type,
            edge.association_name,
            edge.target_file or "",
        ),
    )


def build_rails_annotations(
    *,
    analysis: RubyAnalysis,
) -> List[RailsAnnotation]:
    """
    Emit per-file Rails role and DSL presence annotations for nodefacts.
    """
    annotations: List[RailsAnnotation] = []

    for rel, pf in (analysis.files or {}).items():
        rails = pf.rails
        if not rails:
            continue

        role = rails.role or "unknown"
        if role != "unknown":
            annotations.append(
                RailsAnnotation(
                    file=str(rel),
                    annotation_type="rails_role",
                    value=role,
                )
            )

        dsl = rails.dsl or {}
        for dsl_key in (
            "associations",
            "callbacks",
            "validations",
            "scopes",
            "routes",
            "async_invocations",
        ):
            items = dsl.get(dsl_key)
            if items:
                annotations.append(
                    RailsAnnotation(
                        file=str(rel),
                        annotation_type=f"has_{dsl_key}",
                        value=str(len(items)),
                    )
                )

    return sorted(annotations, key=lambda annotation: (annotation.file, annotation.annotation_type))


def _association_name_to_class(name: str) -> Optional[str]:
    """
    Heuristic: convert an ActiveRecord association name to a class name.
    "user"        -> "User"
    "blog_posts"  -> "BlogPost"   (naive singularize: strip trailing 's')
    "categories"  -> "Category"   (not attempted — too complex without inflections)
    """
    if not name:
        return None

    s = name.lstrip(":")
    if s.endswith("ies"):
        s = s[:-3] + "y"
    elif s.endswith("ses") or s.endswith("xes"):
        s = s[:-2]
    elif s.endswith("s") and not s.endswith("ss"):
        s = s[:-1]

    return "".join(part.capitalize() for part in s.split("_") if part) or None
