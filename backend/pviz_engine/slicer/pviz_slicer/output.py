# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.output
==================
Shared output envelope and serialization utilities used by all slice tools.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional




def make_envelope(
    *,
    tool: str,
    bundle_path: str,
    repo_name: str,
    node_count: int,
    edge_count: int,
    result: Any,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    envelope: Dict[str, Any] = {
        "pviz_slice": True,
        "schema_version": "pviz-slice@v1",
        "tool": tool,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "bundle": {
            "path": bundle_path,
            "repo": repo_name,
            "node_count": node_count,
            "edge_count": edge_count,
        },
    }

    if params:
        envelope["params"] = params

    envelope["result"] = result
    return envelope


def _format_size(size_bytes: int) -> str:
    kb = size_bytes / 1024
    if kb < 1024:
        return f"{kb:.1f} KB"
    return f"{kb / 1024:.2f} MB"


def _format_count(value: Any) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.3f}".rstrip("0").rstrip(".")
    return str(value)


def _short_value(value: Any, *, max_len: int = 120) -> str:
    if isinstance(value, (dict, list, tuple, set)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = _format_count(value)

    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def _print_write_summary(
    envelope: Dict[str, Any],
    output_path: Path,
    *,
    mode: str,
) -> None:
    size_str = _format_size(output_path.stat().st_size)

    bundle = envelope.get("bundle", {})
    nodes = _format_count(bundle.get("node_count", "?"))
    edges = _format_count(bundle.get("edge_count", "?"))

    result = envelope.get("result", {})
    extra = ""

    if isinstance(result, dict):
        summary = result.get("summary")
        if isinstance(summary, dict):
            exported = (
                summary.get("nodes_exported")
                or summary.get("rows_exported")
                or summary.get("symbols_exported")
                or summary.get("symbols_matched")
                or summary.get("total_edges")
                or summary.get("total_nodes")
            )
            if exported is not None:
                extra = f" exported={_format_count(exported)}"

    # PVIZ-210 (PASS-80): print the absolute path so an agent can find the
    # slice whatever its CWD or the -o form used.
    print(
        f"  Wrote {output_path.resolve()} "
        f"[{mode}] "
        f"({size_str}) | "
        f"nodes={nodes} edges={edges}{extra}"
    )


def _standard_path(output_path: Path) -> Path:
    if output_path.suffix == ".gz":
        output_path = output_path.with_suffix("")

    if output_path.suffix != ".json":
        output_path = output_path.with_suffix(".json")

    return output_path


def _write_standard(
    envelope: Dict[str, Any],
    output_path: Path,
    *,
    pretty: bool = True,
) -> Path:
    output_path = _standard_path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as f:
        if pretty:
            json.dump(envelope, f, indent=2, ensure_ascii=False)
        else:
            json.dump(envelope, f, ensure_ascii=False, separators=(",", ":"))

    _print_write_summary(envelope, output_path, mode="standard")
    return output_path


def write_output(
    envelope: Dict[str, Any],
    output_path: str | Path,
    *,
    pretty: bool = True,
) -> Dict[str, Path]:
    """Write the slice as JSON (the standard form; the minified "compressed" variant was retired on 2026-12-12)."""
    return {"standard": _write_standard(envelope, Path(output_path), pretty=pretty)}


def _print_section(title: str) -> None:
    print(f"  {title}:")


def _print_format_metadata(fmt: Dict[str, Any]) -> None:
    encoding = fmt.get("encoding")
    if encoding:
        print(f"  format.encoding: {encoding}")

    for key in (
        "row_schema",
        "node_schema",
        "edge_schema",
        "scc_schema",
        "reason_key_schema",
    ):
        schema = fmt.get(key)
        if schema:
            print(f"  format.{key}: {schema}")

    notes = fmt.get("notes")
    if isinstance(notes, list) and notes:
        print(f"  format.notes: {_format_count(len(notes))}")

def _print_nested_counts(
    value: Dict[str, Any],
    *,
    indent: int = 4,
    max_depth: int = 2,
    depth: int = 0,
) -> None:
    prefix = " " * indent

    for key, item in value.items():
        if isinstance(item, dict) and depth < max_depth:
            print(f"{prefix}{key}:")
            _print_nested_counts(
                item,
                indent=indent + 2,
                max_depth=max_depth,
                depth=depth + 1,
            )
        elif isinstance(item, (list, tuple, set)):
            print(f"{prefix}{key}: {_format_count(len(item))}")
        else:
            print(f"{prefix}{key}: {_format_count(item)}")


def _print_summary_block(summary: Any) -> None:
    if not isinstance(summary, dict) or not summary:
        return

    _print_section("summary")

    for key, value in summary.items():
        if isinstance(value, dict):
            if not value:
                continue
            print(f"    {key}:")
            _print_nested_counts(value, indent=6, max_depth=2)
        elif isinstance(value, (list, tuple, set)):
            print(f"    {key}: {_format_count(len(value))}")
        else:
            print(f"    {key}: {_format_count(value)}")

def _print_named_counts(title: str, value: Any) -> None:
    if not isinstance(value, dict) or not value:
        return

    print(f"    {title}:")
    _print_nested_counts(value, indent=6, max_depth=2)


def _print_len(name: str, value: Any) -> None:
    if isinstance(value, (list, dict, tuple, set)):
        print(f"    {name}: {_format_count(len(value))}")


def _print_dict_lengths(group_name: str, data: Any) -> None:
    if not isinstance(data, dict) or not data:
        return

    _print_section(group_name)
    for key, value in data.items():
        _print_len(key, value)


def _print_result_schema(result: Dict[str, Any]) -> None:
    schema = result.get("schema")
    if schema:
        print(f"  result.schema: {schema}")


def _print_target(result: Dict[str, Any]) -> None:
    target = result.get("target")
    if not isinstance(target, dict):
        return

    _print_section("target")
    resolved = target.get("resolved")
    found = target.get("found")
    input_value = target.get("input")

    if input_value:
        print(f"    input: {input_value}")
    if resolved:
        print(f"    resolved: {resolved}")
    if found is not None:
        print(f"    found: {bool(found)}")

def _print_counts(result: Dict[str, Any]) -> None:
    count_fields = (
        # Existing/general
        "totals",
        "size_distribution",
        "by_language",
        "by_extension",
        "edge_kinds",

        # language-facts / language-facts-summary
        "languages_seen",
        "fact_keys_seen",
        "rails_roles_seen",
        "payload_counts",
        "by_fact_key",
        "by_framework_role",

        # node-summary additions
        "by_rails_role",
        "by_language_fact_key",
        "by_rails_dsl_key",

        # symbol-list / symbol-detail
        "by_kind",
        "by_source",

        # call-diagnostics
        "by_status",
        "by_reason",
        "bundle_coverage",

        # hub-summary addition
        "language_hubs",
    )

    printed_counts = False
    for key in count_fields:
        value = result.get(key)
        if isinstance(value, dict) and value:
            if not printed_counts:
                _print_section("counts")
                printed_counts = True
            _print_named_counts(key, value)


def _print_structures(result: Dict[str, Any]) -> None:
    structure_fields = (
        # Existing
        "directories",
        "tree",
        "node_ids",
        "nodes",
        "grouped_edges",
        "sccs",
        "components",
        "component_edges",
        "largest_nodes",
        "largest_sccs",
        "layers",
        "edges",
        "exact_roots",
        "structural_candidates",
        "most_touched_production_nodes",
        "broadest_test_files",
        "untouched_production_nodes",
        "untouched_directory_hotspots",
        "tests",
        "dependencies",
        "rows",
        "directory_touch_summary",
        "language_facts",

        # revised node-summary
        "largest_method_nodes",
        "largest_declaration_nodes",
        "largest_require_nodes",

        # language-facts-summary
        "top_fact_keys",
        "top_nodes_by_declarations",
        "top_nodes_by_methods",
        "top_nodes_by_requires",

        # symbol-detail
        "matches",
        "incoming_edges",
        "outgoing_edges",
    )

    printed_structures = False
    for key in structure_fields:
        value = result.get(key)
        if isinstance(value, (list, dict, tuple, set)):
            if not printed_structures:
                _print_section("structures")
                printed_structures = True
            _print_len(key, value)


def _print_previews_and_hubs(result: Dict[str, Any]) -> None:
    _print_dict_lengths("previews", result.get("previews"))
    _print_dict_lengths("node_hubs", result.get("node_hubs"))
    _print_dict_lengths("directory_hubs", result.get("directory_hubs"))
    _print_dict_lengths("reason_hubs", result.get("reason_hubs"))
    _print_dict_lengths("language_hubs", result.get("language_hubs"))
    _print_dict_lengths("aggregates", result.get("aggregates"))

def print_summary(envelope: Dict[str, Any]) -> None:
    """Print a brief generic summary of a completed slice to stdout."""
    tool = envelope.get("tool", "unknown")
    bundle = envelope.get("bundle", {})
    result = envelope.get("result", {})
    params = envelope.get("params", {})

    print(f"\n{'=' * 60}")
    print(f"  Tool:   {tool}")
    print(f"  Repo:   {bundle.get('repo', '?')}")
    print(f"  Nodes:  {_format_count(bundle.get('node_count', '?'))}")
    print(f"  Edges:  {_format_count(bundle.get('edge_count', '?'))}")

    if isinstance(params, dict) and params:
        _print_section("params")
        for key, value in params.items():
            print(f"    {key}: {_short_value(value)}")

    if isinstance(result, dict):
        _print_result_schema(result)

        fmt = result.get("format")
        if isinstance(fmt, dict):
            _print_format_metadata(fmt)

        _print_target(result)
        _print_summary_block(result.get("summary"))
        _print_counts(result)
        _print_structures(result)
        _print_previews_and_hubs(result)

        warnings = result.get("warnings")
        if warnings:
            print(f"  warnings: {_format_count(len(warnings))}")

    print(f"{'=' * 60}\n")