# SPDX-License-Identifier: AGPL-3.0-only
# backend/services/slice_outputs.py

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List


def output_stem_from_filename(filename: str) -> str:
    if filename.endswith(".json"):
        return filename[: -len(".json")]

    return filename


def slice_id_from_filename(filename: str) -> str:
    stem = output_stem_from_filename(filename)

    # New preferred form:
    #   <job_id>__<mode>__<slice_id>
    if "__" in stem:
        return stem.rsplit("__", 1)[-1]

    # Backward-compatible old form:
    #   <slice_id>
    return stem


def normalized_filename(slice_id: str) -> str:
    """
    Build a clean, stable filename from the slice id: <slice_id>.json.

    The slicer produces files named <job_id>__<mode>__<slice_id>.json; this keeps the S3 key keyed purely by
    source_job_id + slice content, with no mode or slice_job_id leaking into the filename.
    """
    return f"{slice_id}.json"


def collect_slice_outputs(
    *,
    output_dir: Path,
    requested_slices: List[str],
) -> List[Dict[str, Any]]:
    requested = {str(slice_id) for slice_id in requested_slices}
    records: List[Dict[str, Any]] = []

    if not output_dir.exists():
        return records

    for path in sorted(output_dir.glob("*.json")):
        if not path.is_file():
            continue

        filename = path.name
        slice_id = slice_id_from_filename(filename)

        if slice_id not in requested:
            continue

        records.append(
            {
                "slice_id": slice_id,
                "format": "standard",
                "file_path": str(path),
                "filename": normalized_filename(slice_id),
                "size_bytes": path.stat().st_size,
            }
        )

    return records
