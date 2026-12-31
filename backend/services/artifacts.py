# SPDX-License-Identifier: AGPL-3.0-only
# services/artifacts.py
# UPDATED VERSION with dual-format support

from __future__ import annotations

from pathlib import Path
from datetime import datetime, timedelta
from typing import Tuple, Dict, Any, Optional, TYPE_CHECKING, Literal, List
import json

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from settings import settings  # adjust import if yours is backend.settings
from services.side_files import SIDE_FILE_SUFFIXES, side_file_key, side_file_path

if TYPE_CHECKING:
    from services.analyzer import AnalyzerResult


_session = boto3.session.Session()


def _make_s3(endpoint_url: str):
    return _session.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
        region_name=settings.aws_region,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},  # ✅ required for DO Spaces in many setups
        ),
    )


# internal for uploads / server-side operations
s3_internal = _make_s3(settings.pviz_s3_endpoint_internal)

# public for presigned URLs handed to users
s3_public = _make_s3(settings.pviz_s3_endpoint_public)


def _ensure_bucket() -> None:
    try:
        s3_internal.head_bucket(Bucket=settings.pviz_artifacts_bucket)
    except Exception:
        s3_internal.create_bucket(Bucket=settings.pviz_artifacts_bucket)


def save_artifact(file_path: str, job_id: str, user_id: str) -> Tuple[str, int, datetime]:
    """
    LEGACY: Upload a JSON bundle artifact file to S3.

    For new code, use save_artifacts() instead.
    """
    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Artifact source file not found: {src}")

    size_bytes = src.stat().st_size
    created_at = datetime.utcnow()

    artifact_key = f"{settings.pviz_artifacts_prefix}/{user_id}/{job_id}.json"

    _ensure_bucket()

    s3_internal.upload_file(
        Filename=str(src),
        Bucket=settings.pviz_artifacts_bucket,
        Key=artifact_key,
        ExtraArgs={"ContentType": "application/json"},
    )

    return artifact_key, size_bytes, created_at


# Side files (services/side_files.py): written by the engine next to
# its bundle and referenced from it by name and sha256. Stored under keys
# derived from the standard bundle key.
def save_side_files(*, side_files: Dict[str, str], standard_key: str) -> List[str]:
    """Upload the side files of a bundle ({suffix: local path}) next to it.
    Returns the uploaded keys."""
    keys: List[str] = []
    for suffix in sorted(side_files):
        src = Path(side_files[suffix])
        if not src.exists():
            raise FileNotFoundError(f"Side file not found: {src}")
        key = side_file_key(standard_key, suffix)
        s3_internal.upload_file(
            Filename=str(src),
            Bucket=settings.pviz_artifacts_bucket,
            Key=key,
            ExtraArgs={"ContentType": "application/json"},
        )
        keys.append(key)
    return keys


def _is_missing_object(exc: ClientError) -> bool:
    code = str((exc.response or {}).get("Error", {}).get("Code", ""))
    return code in ("404", "NoSuchKey", "NotFound")


def download_side_files(*, standard_key: str, bundle_path: str | Path) -> Dict[str, str]:
    """Stage a stored bundle's side files beside its local copy, named as the
    bundle references them (`<bundle stem><suffix>`).

    Returns {suffix: state}: "staged", "absent" (none stored, e.g. a legacy
    bundle) or "error: ...". Never raises: without a side file the slicer
    falls back to the bundle's own samples and reports that it did.
    """
    states: Dict[str, str] = {}
    for suffix in SIDE_FILE_SUFFIXES:
        dst = side_file_path(Path(bundle_path), suffix)
        try:
            s3_internal.download_file(
                Bucket=settings.pviz_artifacts_bucket,
                Key=side_file_key(standard_key, suffix),
                Filename=str(dst),
            )
            states[suffix] = "staged"
        except ClientError as exc:
            dst.unlink(missing_ok=True)
            states[suffix] = "absent" if _is_missing_object(exc) else f"error: {exc!r}"
        except Exception as exc:
            dst.unlink(missing_ok=True)
            states[suffix] = f"error: {exc!r}"
    return states


def save_artifacts(
    *,
    result: "AnalyzerResult",
    job_id: str,
    user_id: str,
) -> Tuple[str, int, datetime]:
    """
    Upload the analysis bundle (and the side files it references) to S3.

    Returns:
        (standard_key, standard_size, created_at)
    """
    std_src = Path(result.standard_json)
    if not std_src.exists():
        raise FileNotFoundError(f"Standard artifact not found: {std_src}")

    created_at = datetime.utcnow()
    _ensure_bucket()

    standard_key = f"{settings.pviz_artifacts_prefix}/{user_id}/{job_id}.json"
    standard_size = std_src.stat().st_size

    s3_internal.upload_file(
        Filename=str(std_src),
        Bucket=settings.pviz_artifacts_bucket,
        Key=standard_key,
        ExtraArgs={"ContentType": "application/json",
                   "Metadata": {"pviz-engine": str(getattr(result, "engine_version", "") or "")}},
    )

    # Side files referenced by the bundle
    side_files = getattr(result, "side_files", None) or {}
    if side_files:
        save_side_files(side_files=side_files, standard_key=standard_key)

    return standard_key, standard_size, created_at


def save_text_artifact(*, text: str, key: str, content_type: str = "text/plain; charset=utf-8") -> int:
    """Store a small text artifact (for example START_HERE) under `key`.
    Returns its size in bytes."""
    body = (text or "").encode("utf-8")
    _ensure_bucket()
    s3_internal.put_object(
        Bucket=settings.pviz_artifacts_bucket,
        Key=key,
        Body=body,
        ContentType=content_type,
    )
    return len(body)


def stored_artifact_size(key: str) -> Optional[int]:
    """Size of a stored object, or None when no object exists under `key`.
    Other storage errors are raised."""
    try:
        head = s3_internal.head_object(Bucket=settings.pviz_artifacts_bucket, Key=key)
    except ClientError as exc:
        if _is_missing_object(exc):
            return None
        raise
    return int(head.get("ContentLength") or 0)


def generate_artifact_download_url(
    artifact_key: str,
    *,
    expires_seconds: int = 3600,
) -> str:
    """
    Generate presigned GET URL for an artifact key.
    """
    return s3_public.generate_presigned_url(
        ClientMethod="get_object",
        Params={
            "Bucket": settings.pviz_artifacts_bucket,
            "Key": artifact_key,
        },
        ExpiresIn=int(expires_seconds),
    )


# ---------------------------------------------------------------------------
# LLM report + results
# ---------------------------------------------------------------------------

def download_artifact_to_file(
    *,
    artifact_key: str,
    destination_path: str | Path,
) -> Path:
    """
    Download an existing artifact from S3/Spaces to a local file.

    Used by the slicer to fetch the canonical full PViz bundle before
    running pviz_slice.py.
    """
    if not artifact_key or not str(artifact_key).strip():
        raise ValueError("artifact_key is required")

    dst = Path(destination_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    _ensure_bucket()

    s3_internal.download_file(
        Bucket=settings.pviz_artifacts_bucket,
        Key=str(artifact_key),
        Filename=str(dst),
    )

    return dst


def _slice_artifacts_prefix() -> str:
    pref = getattr(settings, "pviz_slice_artifacts_prefix", None)
    if isinstance(pref, str) and pref.strip():
        return pref.strip("/")
    return f"{settings.pviz_artifacts_prefix.strip('/')}/slices"


def save_slice_artifact(
    *,
    file_path: str | Path,
    source_job_id: str,
    slice_job_id: str,
    user_id: str,
    slice_id: str,
    output_format: Literal["standard"],
    filename: str | None = None,
) -> Tuple[str, int, datetime]:
    """
    Upload one generated slice JSON file to S3/Spaces.

    Artifacts are keyed by source_job_id and slice_job_id, so every slice job
    keeps its own files: a later slice job on the same source job (for
    example after a slicer change) never overwrites what an earlier job's
    manifest points to. Manifests stored before this change keep their own
    (source_job_id-only) keys and stay readable.

    Returns:
      (artifact_key, size_bytes, created_at)
    """
    src = Path(file_path)
    if not src.exists():
        raise FileNotFoundError(f"Slice artifact source file not found: {src}")

    if output_format != "standard":
        raise ValueError(f"Unsupported slice output format: {output_format!r}")

    created_at = datetime.utcnow()
    size_bytes = src.stat().st_size

    safe_user_id = str(user_id).replace("/", "_").replace("\\", "_")
    safe_source_job_id = str(source_job_id).replace("/", "_").replace("\\", "_")
    safe_slice_job_id = str(slice_job_id).replace("/", "_").replace("\\", "_")
    safe_slice_id = str(slice_id).replace("/", "_").replace("\\", "_")
    safe_format = str(output_format).replace("/", "_").replace("\\", "_")

    raw_filename = filename or src.name
    safe_filename = (
        str(raw_filename)
        .replace("/", "_")
        .replace("\\", "_")
        .strip()
    )

    if not safe_filename.endswith(".json"):
        safe_filename = f"{safe_filename}.json"

    artifact_key = (
        f"{_slice_artifacts_prefix()}/"
        f"{safe_user_id}/"
        f"{safe_source_job_id}/"
        f"{safe_slice_job_id}/"
        f"{safe_filename}"
    )

    _ensure_bucket()

    s3_internal.upload_file(
        Filename=str(src),
        Bucket=settings.pviz_artifacts_bucket,
        Key=artifact_key,
        ExtraArgs={
            "ContentType": "application/json",
            "Metadata": {
                "artifact-type": "slice",
                "source-job-id": safe_source_job_id,
                "slice-job-id": safe_slice_job_id,
                "slice-id": safe_slice_id,
                "format": safe_format,
            },
        },
    )

    return artifact_key, size_bytes, created_at


def save_slice_artifacts_bundle(
    *,
    artifact_paths: List[Dict[str, Any]],
    source_job_id: str,
    slice_job_id: str,
    user_id: str,
    expires_seconds: int = 3600,
    engine_version: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Upload generated slice outputs and return a frontend-ready manifest.

    engine_version (services.engine_identity) is recorded in the stored manifest
    as "engineVersion" so the slice request cache reuses a result only for the
    engine version that produced it; the API response model does not expose it.

    artifact_paths item shape:
      {
        "slice_id": "scc-summary",
        "format": "standard",
        "file_path": "/tmp/.../scc-summary.json",
        "filename": "scc-summary.json"
      }
    """
    artifacts: list[dict[str, Any]] = []

    for item in artifact_paths:
        slice_id = str(item["slice_id"])
        output_format = item["format"]
        file_path = Path(item["file_path"])
        filename = str(item.get("filename") or file_path.name)

        if output_format != "standard":
            raise ValueError(f"Unsupported slice output format: {output_format!r}")

        artifact_key, size_bytes, created_at = save_slice_artifact(
            file_path=file_path,
            source_job_id=str(source_job_id),
            slice_job_id=str(slice_job_id),
            user_id=str(user_id),
            slice_id=slice_id,
            output_format=output_format,
            filename=filename,
        )

        artifacts.append(
            {
                "sliceId": slice_id,
                "format": output_format,
                "filename": filename,
                "sizeBytes": size_bytes,
                "artifactKey": artifact_key,
                "createdAt": created_at.isoformat() + "Z",
                "downloadUrl": generate_artifact_download_url(
                    artifact_key,
                    expires_seconds=expires_seconds,
                ),
            }
        )

    expires_at = datetime.utcnow() + timedelta(seconds=expires_seconds)

    manifest: Dict[str, Any] = {
        "sliceJobId": str(slice_job_id),
        "status": "complete",
        "expiresAt": expires_at.isoformat() + "Z",
        "artifacts": artifacts,
    }
    if engine_version:
        manifest["engineVersion"] = str(engine_version)
    return manifest


def refresh_slice_manifest_urls(
    manifest: Dict[str, Any],
    *,
    expires_seconds: int = 3600,
) -> Dict[str, Any]:
    """
    Re-sign every artifact's downloadUrl from its stored artifactKey and reset
    expiresAt, so a stored manifest never hands out an expired URL. Artifacts
    without an artifactKey keep their stored URL. Returns a new dict.
    """
    out = dict(manifest)
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list):
        return out

    refreshed: list[Any] = []
    for artifact in artifacts:
        if isinstance(artifact, dict) and artifact.get("artifactKey"):
            artifact = dict(artifact)
            artifact["downloadUrl"] = generate_artifact_download_url(
                str(artifact["artifactKey"]),
                expires_seconds=expires_seconds,
            )
        refreshed.append(artifact)

    out["artifacts"] = refreshed
    out["expiresAt"] = (datetime.utcnow() + timedelta(seconds=expires_seconds)).isoformat() + "Z"
    return out

def delete_job_artifacts(standard_key: Optional[str]) -> int:
    """Delete a job's stored objects: the bundle, side files and START_HERE (and the compressed bundle that jobs made
    before 2026-12-12 also stored beside it: its key is derived, a missing object is ignored). Used when a fenced or
    canceled attempt had already uploaded, and when artifacts expire (services.reconciler). Returns the number of
    delete requests sent."""
    from services.side_files import SIDE_FILE_SUFFIXES, side_file_key
    from services.start_here import start_here_key

    keys = []
    if standard_key:
        keys.append(standard_key)
        if standard_key.endswith(".json"):
            keys.append(standard_key[: -len(".json")] + ".compressed.json")
        keys += [side_file_key(standard_key, suffix) for suffix in SIDE_FILE_SUFFIXES]
        keys.append(start_here_key(standard_key))
    for key in keys:
        try:
            s3_internal.delete_object(Bucket=settings.pviz_artifacts_bucket, Key=key)
        except ClientError as exc:
            if not _is_missing_object(exc):
                raise
    return len(keys)


def delete_slice_artifacts(manifest: Optional[Dict[str, Any]]) -> int:
    """Delete the stored outputs listed in a slice manifest (artifactKey)."""
    n = 0
    for artifact in (manifest or {}).get("artifacts") or []:
        key = artifact.get("artifactKey") if isinstance(artifact, dict) else None
        if key:
            try:
                s3_internal.delete_object(Bucket=settings.pviz_artifacts_bucket, Key=str(key))
                n += 1
            except ClientError as exc:
                if not _is_missing_object(exc):
                    raise
    return n
