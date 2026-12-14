"""SPEC-09: FAISS snapshot manifests, license gate, face auth wiring."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

import src.face.api.auth as auth
from src.face.snapshot import (
    build_manifest,
    check_model_license,
    load_manifest,
    publish_snapshot,
    verify_manifest,
)


def test_license_gate_approved_and_fail_closed():
    entry = check_model_license("buffalo_l")
    assert entry["approved"] is True
    with pytest.raises(PermissionError):
        check_model_license("some-unapproved-model-pack")


def test_manifest_roundtrip_and_tamper_detection(tmp_path):
    index = tmp_path / "faces.faiss"
    index.write_bytes(b"fake-index-bytes" * 100)
    manifest = build_manifest(index, model_id="buffalo_l", dim=512, count=3)
    assert verify_manifest(manifest, index) is True
    index.write_bytes(b"tampered")
    assert verify_manifest(manifest, index) is False


def test_publish_snapshot_atomic_and_refuses_mismatch(tmp_path):
    staging = tmp_path / "staging.faiss"
    final = tmp_path / "published" / "faces.faiss"
    staging.write_bytes(b"index-v1")
    manifest = build_manifest(staging, model_id="buffalo_l", dim=512, count=1)
    manifest_file = publish_snapshot(staging, final, manifest)
    assert final.read_bytes() == b"index-v1"
    assert load_manifest(manifest_file)["sha256"] == manifest["sha256"]
    assert verify_manifest(load_manifest(manifest_file), final) is True

    staging2 = tmp_path / "staging2.faiss"
    staging2.write_bytes(b"index-v2-different")
    with pytest.raises(ValueError, match="does not match"):
        publish_snapshot(staging2, final, manifest)
    assert final.read_bytes() == b"index-v1"  # unchanged


@pytest.mark.asyncio
async def test_require_token_semantics(monkeypatch):
    monkeypatch.setattr(auth.settings, "api_token", "", raising=False)
    await auth.require_token(credentials=None)  # empty token: auth disabled

    monkeypatch.setattr(auth.settings, "api_token", "secret-token", raising=False)
    with pytest.raises(HTTPException) as exc:
        await auth.require_token(credentials=None)
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        await auth.require_token(
            credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="wrong")
        )
    await auth.require_token(
        credentials=HTTPAuthorizationCredentials(scheme="Bearer", credentials="secret-token")
    )


def test_face_mount_wires_require_token_dependency():
    from fastapi import FastAPI

    from src.api.face_mount import mount_face_api
    from src.face.api.auth import require_token

    app = FastAPI()
    mounted = mount_face_api(app)
    assert mounted, "expected at least one face router to mount"
    # FastAPI >=0.137 keeps included routers lazy: the dependency lives on
    # include_context.dependencies (prefix /api/face), not on flattened routes.
    calls = []
    prefixes = []
    for route in app.routes:
        ctx = getattr(route, "include_context", None)
        if ctx is None:
            continue
        prefixes.append(getattr(ctx, "prefix", ""))
        calls.extend(dep.dependency for dep in (getattr(ctx, "dependencies", None) or []))
    assert "/api/face" in prefixes
    assert require_token in calls
