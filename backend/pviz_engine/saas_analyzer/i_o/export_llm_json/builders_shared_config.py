# SPDX-License-Identifier: AGPL-3.0-only
# i_o/export_llm_json/builders_shared_config.py
"""
bundle["shared_configuration"] (REMEDIATION_PLAN Phase 7, decision 2).

Two files that read the same environment variable share a SETTING. Neither depends on the other: a change to
one of them reaches the other only through the value somebody deploys. Until Phase 7 that link was a
`crosstalk` edge of the module graph (from a Python reader to a TypeScript reader, never the other pairs), so it
counted as a dependency, could close a cycle and made hubs of configuration modules.

It is now its own relation: one row per variable read by two or more files, with its readers. It is not in
`edges`, not in cycles, hubs or blast radius.

Sources: the `env_ref` candidates on the nodes (`os.getenv("X")`, `os.environ["X"]`, `process.env.X`,
`import.meta.env.X`, ..), which the Python and TypeScript / JavaScript extractors record, and the `config_reads`
rows of the framework facts of every other language (analyzer/framework/config_reads.py: `os.Getenv("X")`,
`System.getenv("X")`, `std::env::var("X")`, `Environment.GetEnvironmentVariable("X")`, `getenv('X')` /
`env('X')`, `ENV["X"]`). Only reads with a literal name are known.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

CANDIDATE_FIELDS = {
    "crosstalk_candidates_py_v1": "python",
    "crosstalk_candidates_ts_v1": "typescript_javascript",
}
_LANGUAGES = ("csharp", "go", "java", "kotlin", "php", "python", "ruby", "rust", "typescript_javascript")
_CAP_VARIABLES = 200
_CAP_READERS = 50


def _candidates(value: Any) -> Iterable[Mapping[str, Any]]:
    """Candidate rows of a node field: a list of records, or the table form (schema + legend + rows)."""
    if isinstance(value, list):
        return [c for c in value if isinstance(c, Mapping)]
    if isinstance(value, Mapping) and isinstance(value.get("rows"), list):
        legend = value.get("legend") if isinstance(value.get("legend"), Mapping) else {}
        names = [str(legend.get(f, f)) for f in (value.get("schema") or ())]
        return [dict(zip(names, row)) for row in value["rows"] if isinstance(row, list)]
    return []


def build_shared_configuration(nodes: Optional[Mapping[str, Any]],
                               framework_facts: Optional[Mapping[str, Mapping[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """The section, or None when no file of the repository reads an environment variable."""
    readers: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for lang in sorted(framework_facts or {}):
        for r in (framework_facts or {})[lang].get("config_reads") or ():
            if not isinstance(r, Mapping) or r.get("kind") != "environment_variable" or not r.get("name") or not r.get("file"):
                continue
            slot = readers.setdefault(str(r["name"]), {}).setdefault(
                str(r["file"]), {"file": str(r["file"]), "language": str(r.get("language") or lang), "lines": []})
            line = r.get("line")
            if isinstance(line, int) and line > 0 and line not in slot["lines"]:
                slot["lines"].append(line)
    for nid in sorted(nodes or {}):
        node = (nodes or {})[nid]
        if not isinstance(node, Mapping):
            continue
        for field, language in CANDIDATE_FIELDS.items():
            for cand in _candidates(node.get(field)):
                if cand.get("kind") != "env_ref":
                    continue
                meta = cand.get("meta") if isinstance(cand.get("meta"), Mapping) else {}
                join = str(cand.get("join") or "")
                name = str(meta.get("var") or (join[4:] if join.startswith("env:") else "")).strip()
                if not name:
                    continue
                slot = readers.setdefault(name, {}).setdefault(str(nid), {"file": str(nid), "language": language, "lines": []})
                where = cand.get("where") if isinstance(cand.get("where"), Mapping) else {}
                line = where.get("line")
                if isinstance(line, int) and line > 0 and line not in slot["lines"]:
                    slot["lines"].append(line)
    if not readers:
        return None
    rows: List[Dict[str, Any]] = []
    cross_language = 0
    for name in sorted(readers):
        files = [readers[name][f] for f in sorted(readers[name])]
        if len(files) < 2:
            continue
        languages = sorted({f["language"] for f in files})
        cross_language += len(languages) > 1
        for f in files:
            f["lines"] = sorted(f["lines"])[:20]
        row: Dict[str, Any] = {"name": name, "kind": "environment_variable", "files": len(files), "languages": languages,
                               "readers": files[:_CAP_READERS]}
        if len(files) > _CAP_READERS:
            row["readers_truncated"] = True
        rows.append(row)
    rows.sort(key=lambda r: (-int(r["files"]), str(r["name"])))
    return {
        "summary": {
            "variables_read": len(readers),
            "shared_variables": len(rows),
            "cross_language_variables": cross_language,
            "languages_with_readers": list(_LANGUAGES),
        },
        "variables": rows[:_CAP_VARIABLES],
        **({"variables_truncated": True} if len(rows) > _CAP_VARIABLES else {}),
        "note": ("Files that read the same environment variable. A shared setting, not a dependency: these rows "
                 "are not in `edges` and do not count in cycles, hubs or blast radius. Only reads with a literal "
                 "name are known."),
    }
