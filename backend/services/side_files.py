# SPDX-License-Identifier: AGPL-3.0-only
# services/side_files.py
"""
Side files of an analysis bundle.

The analyzer writes up to three files next to the bundle and references each
from the bundle by name (`<bundle stem><suffix>`, same directory) and sha256:

  .call_diagnostics.json  call_graph.diagnostics_population: every UNRESOLVED,
                          AMBIGUOUS and EXTERNAL call-site row
  .framework_facts.json   framework.population: the complete framework facts
  .code_quality.json      code_quality.population: every dead-code candidate, dead module, unused
                          export and duplicate group (REMEDIATION Phase 5; the bundle lists the first few)

Bundles of the former legacy analyzer (before P3) have neither. Storage keys are derived from the job's
standard bundle key, so no database column records them.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Tuple

SIDE_FILE_SUFFIXES: Tuple[str, ...] = (".call_diagnostics.json", ".framework_facts.json", ".code_quality.json")


def _stem(name: str) -> str:
    return name[: -len(".json")] if name.endswith(".json") else name


def side_file_key(standard_key: str, suffix: str) -> str:
    """`<prefix>/<user>/<job>.json` -> `<prefix>/<user>/<job><suffix>`."""
    if suffix not in SIDE_FILE_SUFFIXES:
        raise ValueError(f"Unknown side file suffix: {suffix!r}")
    return f"{_stem(standard_key)}{suffix}"


def side_file_path(bundle_path: Path, suffix: str) -> Path:
    """Where a side file sits for a local bundle: `<dir>/<bundle stem><suffix>`."""
    if suffix not in SIDE_FILE_SUFFIXES:
        raise ValueError(f"Unknown side file suffix: {suffix!r}")
    bundle_path = Path(bundle_path)
    return bundle_path.with_name(f"{_stem(bundle_path.name)}{suffix}")


def side_files_beside(bundle_path: Path) -> Dict[str, str]:
    """{suffix: path} for each side file present next to a local bundle."""
    found: Dict[str, str] = {}
    for suffix in SIDE_FILE_SUFFIXES:
        p = side_file_path(bundle_path, suffix)
        if p.is_file():
            found[suffix] = str(p)
    return found
