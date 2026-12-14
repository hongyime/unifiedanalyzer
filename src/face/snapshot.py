"""SPEC-09: FAISS snapshot manifests + model license gate.

A published snapshot is an index file plus a sidecar manifest
(<index name>.manifest.json) recording model_id, embedding dimension,
vector count, byte size, and sha256. publish order is verify-staging ->
atomic index replace -> atomic manifest replace, so a crash between the
replaces leaves a mismatched pair that verify_manifest rejects (fail
closed) rather than silently serving a mixed index.

License gate: check_model_license is fail-closed. buffalo_l is approved
only on the recorded basis that this deployment is non-commercial/personal
(Bryan, 2026-12-14); InsightFace open model packages are otherwise
non-commercial-research-only (src/face engine LICENSING.md upstream).
YuNet/SFace entries record already-deployed OpenCV models; re-verify
their terms before any redistribution.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

APPROVED_MODELS: dict[str, dict] = {
    "buffalo_l": {
        "license": "InsightFace open models: non-commercial research only",
        "approved": True,
        "basis": "non-commercial personal deployment accepted by Bryan 2026-12-14",
    },
    "buffalo_m": {
        "license": "InsightFace open models: non-commercial research only",
        "approved": True,
        "basis": "same buffalo pack family + non-commercial basis as buffalo_l (2026-12-14)",
    },
    "face_detection_yunet_2023mar": {
        "license": "OpenCV Zoo model (already deployed)",
        "approved": True,
        "basis": "pre-existing deployment; re-verify before redistribution",
    },
    "face_recognition_sface_2021dec": {
        "license": "OpenCV Zoo model (already deployed)",
        "approved": True,
        "basis": "pre-existing deployment; re-verify before redistribution",
    },
}


def check_model_license(model_id: str) -> dict:
    """Return the approval record for model_id, or raise PermissionError."""
    entry = APPROVED_MODELS.get(model_id)
    if entry is None or not entry.get("approved"):
        raise PermissionError(
            f"model {model_id!r} is not on the approved list; refusing to load"
        )
    return entry


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_manifest(index_path, *, model_id: str, dim: int, count: int) -> dict:
    check_model_license(model_id)
    path = Path(index_path)
    return {
        "model_id": model_id,
        "dim": int(dim),
        "count": int(count),
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def verify_manifest(manifest: dict, index_path) -> bool:
    path = Path(index_path)
    try:
        return (
            path.stat().st_size == int(manifest["bytes"])
            and sha256_file(path) == manifest["sha256"]
        )
    except (OSError, KeyError, TypeError, ValueError):
        return False


def manifest_path_for(index_path) -> Path:
    path = Path(index_path)
    return path.with_name(path.name + ".manifest.json")


def load_manifest(manifest_path) -> dict:
    return json.loads(Path(manifest_path).read_text())


def publish_snapshot(staging_index, final_index, manifest: dict) -> Path:
    """Verify staging, atomically replace final index, then its manifest.

    Returns the manifest path. Raises ValueError (publishing nothing) when
    the manifest does not match the staging file.
    """
    staging = Path(staging_index)
    final = Path(final_index)
    if not verify_manifest(manifest, staging):
        raise ValueError("manifest does not match staging index; refusing to publish")
    check_model_license(manifest["model_id"])
    final.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staging, final)
    manifest_file = manifest_path_for(final)
    tmp = manifest_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    os.replace(tmp, manifest_file)
    return manifest_file
