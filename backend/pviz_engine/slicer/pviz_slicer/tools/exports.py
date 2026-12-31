# SPDX-License-Identifier: AGPL-3.0-only
"""Graph and findings exports of a bundle (2026-12-02): DOT, GraphML, Mermaid and SARIF 2.1.0.

  dot | graphml | mermaid   the module graph: one node per analyzed file, one edge per structural dependency
                            (the edges cycle detection uses; name-level links and cross-runtime joins are left out).
                            `--path-prefix` keeps the files under a directory; `--max-nodes` keeps the most connected
                            files (Mermaid's renderers fail on large graphs, so its default is lower).
  sarif                     findings as SARIF 2.1.0 results, for code-scanning tools:
                              pviz/import-cycle      one result per file in an import cycle (the cycle's size and
                                                     members in the message and properties)
                              pviz/dead-code         the bundle's dead-code candidates (confidence >= --min-confidence)
                              pviz/architecture-rule the bundle's architecture rule violations, when the analyzed
                                                     repository declares rules (bundle `architecture` section)

Every output is deterministic (sorted ids), so two exports of the same bundle are byte-identical.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote as _quote
from xml.sax.saxutils import escape as _xml_escape

# 2026-12-03 (review): file names come from the analysed repository and may hold any character. Each format gets the
# name in a form it can carry: characters XML 1.0 cannot hold (controls, lone surrogates) become U+FFFD in every
# export (they made GraphML no parser reads, and a lone surrogate failed the UTF-8 write of all four formats); a
# Mermaid label has its markup characters written as entity codes (Mermaid renders labels as HTML and Markdown, so
# a file named like a tag was interpreted); a SARIF uri is percent-encoded (a space, `#` or `%` in a path made the
# uri invalid or point elsewhere).
_NOT_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_MERMAID_CODES = {"#": "#35;", '"': "#quot;", "<": "#lt;", ">": "#gt;", "&": "#amp;", "`": "#96;", "|": "#124;",
                  "[": "#91;", "]": "#93;", "{": "#123;", "}": "#125;", "(": "#40;", ")": "#41;", "*": "#42;",
                  "_": "#95;", "~": "#126;", "\\": "#92;"}


def _clean(s: str) -> str:
    return _NOT_XML.sub("\ufffd", s)


def _one_line(s: str) -> str:
    return re.sub(r"[\t\n\r]+", " ", _clean(s))


def _xml(s: str, entities: Optional[Mapping[str, str]] = None) -> str:
    return _xml_escape(_one_line(s), dict(entities or {}))

FORMATS = ("dot", "graphml", "mermaid", "sarif")
SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
MERMAID_DEFAULT_MAX_NODES = 150


def _structural_edges(graph: Any) -> List[Tuple[str, str, str]]:
    nodes = graph.nodes
    out = set()
    for e in graph.edges:
        raw = getattr(e, "_raw", None) or {}
        if raw.get("structural") is False or e.src == e.dst or e.src not in nodes or e.dst not in nodes:
            continue
        out.add((e.src, e.dst, str(e.kind or "")))
    return sorted(out)


def module_graph(graph: Any, *, path_prefix: Optional[str] = None, max_nodes: Optional[int] = None
                 ) -> Tuple[List[str], List[Tuple[str, str, str]], bool]:
    """(node ids, edges, truncated): the structural graph, filtered by path prefix, then capped to the max_nodes
    files with the most incident edges (ties by id)."""
    edges = _structural_edges(graph)
    prefix = (path_prefix or "").strip("/")
    keep = sorted(n for n in graph.nodes if not prefix or str(graph.nodes[n].file or n).startswith(prefix + "/")
                  or str(graph.nodes[n].file or n) == prefix)
    keep_set = set(keep)
    edges = [e for e in edges if e[0] in keep_set and e[1] in keep_set]
    truncated = False
    if max_nodes is not None and max_nodes > 0 and len(keep) > max_nodes:
        degree: Dict[str, int] = {}
        for s, d, _k in edges:
            degree[s] = degree.get(s, 0) + 1
            degree[d] = degree.get(d, 0) + 1
        keep = sorted(sorted(keep, key=lambda n: (-degree.get(n, 0), n))[:max_nodes])
        keep_set = set(keep)
        edges = [e for e in edges if e[0] in keep_set and e[1] in keep_set]
        truncated = True
    return keep, edges, truncated


def _dot_id(s: str) -> str:
    return '"' + _one_line(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def to_dot(graph: Any, nodes: Sequence[str], edges: Sequence[Tuple[str, str, str]]) -> str:
    lines = [f"digraph {_dot_id(graph.repo_name or 'pviz')} {{", "  rankdir=LR;", "  node [shape=box, fontsize=10];"]
    for n in nodes:
        rec = graph.nodes[n]
        lines.append(f"  {_dot_id(n)} [label={_dot_id(str(rec.file or n))}, language={_dot_id(str(rec.language or ''))}"
                     + (f", scc_size={int(rec.scc_size)}" if (rec.scc_size or 0) > 1 else "") + "];")
    for s, d, k in edges:
        lines.append(f"  {_dot_id(s)} -> {_dot_id(d)} [kind={_dot_id(k)}];")
    lines.append("}")
    return "\n".join(lines) + "\n"


def to_graphml(graph: Any, nodes: Sequence[str], edges: Sequence[Tuple[str, str, str]]) -> str:
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">',
           '  <key id="file" for="node" attr.name="file" attr.type="string"/>',
           '  <key id="language" for="node" attr.name="language" attr.type="string"/>',
           '  <key id="sloc" for="node" attr.name="sloc" attr.type="int"/>',
           '  <key id="scc_size" for="node" attr.name="scc_size" attr.type="int"/>',
           '  <key id="kind" for="edge" attr.name="kind" attr.type="string"/>',
           f'  <graph id="{_xml(graph.repo_name or "pviz", {chr(34): "&quot;"})}" edgedefault="directed">']
    for n in nodes:
        rec = graph.nodes[n]
        out.append(f'    <node id="{_xml(n, {chr(34): "&quot;"})}">')
        out.append(f'      <data key="file">{_xml(str(rec.file or n))}</data>')
        out.append(f'      <data key="language">{_xml(str(rec.language or ""))}</data>')
        if rec.sloc is not None:
            out.append(f'      <data key="sloc">{int(rec.sloc)}</data>')
        out.append(f'      <data key="scc_size">{int(rec.scc_size or 1)}</data>')
        out.append("    </node>")
    for i, (s, d, k) in enumerate(edges):
        q = {chr(34): "&quot;"}
        out.append(f'    <edge id="e{i}" source="{_xml(s, q)}" target="{_xml(d, q)}">'
                   f'<data key="kind">{_xml(k)}</data></edge>')
    out += ["  </graph>", "</graphml>"]
    return "\n".join(out) + "\n"


def to_mermaid(graph: Any, nodes: Sequence[str], edges: Sequence[Tuple[str, str, str]]) -> str:
    ids = {n: f"n{i}" for i, n in enumerate(nodes)}
    lines = ["flowchart LR"]
    for n in nodes:
        label = "".join(_MERMAID_CODES.get(ch, ch) for ch in _one_line(str(graph.nodes[n].file or n)))
        lines.append(f'  {ids[n]}["{label}"]')
    for s, d, _k in edges:
        lines.append(f"  {ids[s]} --> {ids[d]}")
    return "\n".join(lines) + "\n"


def _locations(file: Any, line: Optional[int] = None) -> List[Dict[str, Any]]:
    """The result's locations: none for a finding without a file (the literal uri "None" used to be written)."""
    if not isinstance(file, str) or not file:
        return []
    loc: Dict[str, Any] = {"physicalLocation": {"artifactLocation": {"uri": _quote(_one_line(file), safe="/")}}}
    if isinstance(line, int) and line > 0:
        loc["physicalLocation"]["region"] = {"startLine": line}
    return [loc]


def to_sarif(graph: Any, *, min_confidence: float = 0.7, tool_version: Optional[str] = None) -> str:
    rules = [
        {"id": "pviz/import-cycle", "name": "ImportCycle",
         "shortDescription": {"text": "File is part of an import cycle"}, "defaultConfiguration": {"level": "warning"}},
        {"id": "pviz/dead-code", "name": "DeadCode",
         "shortDescription": {"text": "Declaration with no caller found in the repository"},
         "defaultConfiguration": {"level": "note"}},
        {"id": "pviz/architecture-rule", "name": "ArchitectureRule",
         "shortDescription": {"text": "Dependency or structure forbidden by the repository's architecture rules"},
         "defaultConfiguration": {"level": "error"}},
    ]
    results: List[Dict[str, Any]] = []
    # import cycles: one result per member file (structural SCCs of size > 1)
    members: Dict[str, List[str]] = {}
    for n, rec in graph.nodes.items():
        if (rec.scc_size or 0) > 1 and rec.scc_id:
            members.setdefault(str(rec.scc_id), []).append(str(rec.file or n))
    for scc, files in sorted(members.items()):
        files = sorted(files)
        for f in files:
            results.append({
                "ruleId": "pviz/import-cycle", "level": "warning",
                "message": {"text": f"{f} is in an import cycle of {len(files)} files"
                            + (": " + ", ".join(files[:8]) + (", ..." if len(files) > 8 else ""))},
                "locations": _locations(f),
                "partialFingerprints": {"pvizCycle": scc},
                "properties": {"cycle_size": len(files), "cycle_id": scc},
            })
    dead = (graph.code_quality.get("dead_code") or {}) if isinstance(graph.code_quality, Mapping) else {}
    for d in sorted(dead.get("top_candidates") or (), key=lambda x: (str(x.get("file")), int(x.get("line") or 0),
                                                                       str(x.get("symbol")))):
        conf = d.get("confidence")
        if not isinstance(conf, (int, float)) or conf < min_confidence:
            continue
        what = d.get("symbol") or d.get("file")
        results.append({
            "ruleId": "pviz/dead-code", "level": "note",
            "message": {"text": f"{d.get('finding_type', 'unused')}: {what} (confidence {conf:.2f}): {d.get('reason', '')}"[:900]},
            "locations": _locations(d.get("file"), d.get("line")),
            "properties": {"confidence": conf, "finding_type": d.get("finding_type"), "symbol": d.get("symbol")},
        })
    arch = (getattr(graph, "architecture", None) or {})
    for v in sorted(arch.get("violations") or (), key=lambda x: (str(x.get("rule")), str(x.get("file")),
                                                                  str(x.get("target")))):
        results.append({
            "ruleId": "pviz/architecture-rule", "level": "error",
            "message": {"text": str(v.get("message") or v.get("rule"))[:900]},
            "locations": _locations(v.get("file"), v.get("line")),
            "properties": {k: v.get(k) for k in ("rule", "kind", "target") if v.get(k) is not None},
        })
    driver: Dict[str, Any] = {"name": "PViz", "informationUri": "https://github.com/mikebmac86/pviz_oss",
                              "rules": rules}
    if tool_version:
        driver["version"] = tool_version
    props: Dict[str, Any] = {"repository": graph.repo_name}
    if arch.get("violations_truncated"):
        # the bundle keeps the first 2,000 violations: say so, with the full count
        props["architecture_violations_truncated"] = True
        props["architecture_violations_total"] = (arch.get("rules") or {}).get("violations_total")
    doc = {"$schema": SARIF_SCHEMA, "version": "2.1.0",
           "runs": [{"tool": {"driver": driver}, "results": results, "properties": props}]}
    return _clean(json.dumps(doc, indent=2, sort_keys=False, ensure_ascii=False)) + "\n"


def build_export(graph: Any, *, fmt: str, path_prefix: Optional[str] = None, max_nodes: Optional[int] = None,
                 min_confidence: float = 0.7) -> Tuple[str, Dict[str, Any]]:
    """(text, summary) of one export."""
    if fmt not in FORMATS:
        raise ValueError(f"format {fmt!r}: one of {', '.join(FORMATS)}")
    if fmt == "sarif":
        engine = (graph.meta or {}).get("pviz_engine") if isinstance(graph.meta, Mapping) else None
        version = engine.get("version") if isinstance(engine, Mapping) else None
        text = to_sarif(graph, min_confidence=min_confidence, tool_version=version)
        results = json.loads(text)["runs"][0]["results"]
        by_rule: Dict[str, int] = {}
        for r in results:
            by_rule[r["ruleId"]] = by_rule.get(r["ruleId"], 0) + 1
        return text, {"format": fmt, "results": len(results), "results_by_rule": dict(sorted(by_rule.items()))}
    if fmt == "mermaid" and max_nodes is None:
        max_nodes = MERMAID_DEFAULT_MAX_NODES
    nodes, edges, truncated = module_graph(graph, path_prefix=path_prefix, max_nodes=max_nodes)
    text = {"dot": to_dot, "graphml": to_graphml, "mermaid": to_mermaid}[fmt](graph, nodes, edges)
    return text, {"format": fmt, "nodes": len(nodes), "edges": len(edges), "truncated": truncated,
                  "path_prefix": path_prefix, "max_nodes": max_nodes}
