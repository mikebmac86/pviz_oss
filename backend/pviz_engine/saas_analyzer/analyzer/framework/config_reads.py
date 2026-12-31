# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/config_reads.py
"""
Configuration reads (REMEDIATION_PLAN Phase 7, step 3): where a program reads a setting from its environment.

One row per read of an environment variable whose NAME is a literal, in every language whose call arguments
the analysis has:

  Go       `os.Getenv("X")`, `os.LookupEnv("X")`             (the Go call graph's external symbol)
  Java     `System.getenv("X")`                             (java.lang.System: no import, no repository type)
  Kotlin   `System.getenv("X")`
  Rust     `std::env::var("X")`, `std::env::var_os("X")`    (the use-path of the call)
  C#       `Environment.GetEnvironmentVariable("X")`        (the symbol Roslyn bound)
  PHP      `getenv('X')`, `env('X')`                        (no repository function of that name)
  Ruby     `ENV["X"]`, `ENV.fetch("X")`

Python and TypeScript / JavaScript reads are the `env_ref` candidates their extractors already put on the nodes.

The rows are published as `config_reads` of `framework_facts_<language>.json` (only when a run has any) and
joined by name in the export: bundle `shared_configuration`. A read is not a registration and not a call
target; two readers of one variable are not a dependency.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

LANGUAGES = ("csharp", "go", "java", "kotlin", "php", "python", "ruby", "rust", "typescript_javascript")


def make_env_read(*, language: str, file: str, line: Optional[int], name: str, reader: str,
                  caller: Optional[str] = None, adapter: str = "") -> Dict[str, Any]:
    row: Dict[str, Any] = {"kind": "environment_variable", "name": str(name), "language": language, "file": file,
                           "line": int(line) if line else None, "caller_symbol": caller, "reader": reader,
                           "adapter": adapter}
    return {k: v for k, v in row.items() if v not in (None, "")}


def valid_name(name: Any) -> bool:
    """A literal that can be a variable name (`os.Getenv("")` or a name with spaces reads nothing known)."""
    s = str(name or "")
    return bool(s) and len(s) <= 200 and not any(c.isspace() or c in "{}$=" for c in s)


def finalize(rows: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    seen: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        if not isinstance(r, Mapping) or not valid_name(r.get("name")):
            continue
        k = (str(r.get("file")), int(r.get("line") or 0), str(r.get("name")), str(r.get("reader")))
        seen.setdefault(k, dict(r))
    return [seen[k] for k in sorted(seen)]
