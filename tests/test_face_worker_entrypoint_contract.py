"""SPEC-10: face_worker entrypoint contract (replaces dead discovery tests).

The vendored facetracker discovery/DeepSORT stack (src/face/discovery,
src/face/main.py, src/face/pipeline) was compose-unreachable and deleted.
These tests pin the supported contract instead: `python -m src.face_worker`
dispatches argv subcommands to the live functions, with DB work stubbed.
"""
from __future__ import annotations

import importlib.util
import sys

import pytest

import src.face_worker as fw


@pytest.fixture(autouse=True)
def _no_schema(monkeypatch):
    monkeypatch.setattr(fw, "init_schema", lambda: [])


def _run(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["src.face_worker", *argv])
    fw.main()


def test_no_subcommand_is_schema_only(monkeypatch):
    _run(monkeypatch, [])  # must return without touching ingest/loop


def test_ingest_dispatch(monkeypatch):
    seen = {}
    monkeypatch.setattr(fw, "ingest_collector_media", lambda limit=50, tracked_only=False: seen.update(limit=limit, tracked=tracked_only) or {})
    _run(monkeypatch, ["ingest", "7"])
    assert seen == {"limit": 7, "tracked": False}


def test_ingest_tracked_dispatch(monkeypatch):
    seen = {}
    monkeypatch.setattr(fw, "ingest_collector_media", lambda limit=50, tracked_only=False: seen.update(limit=limit, tracked=tracked_only) or {})
    _run(monkeypatch, ["ingest-tracked"])
    assert seen == {"limit": 5000, "tracked": True}


def test_relink_dispatch(monkeypatch):
    seen = {}
    monkeypatch.setattr(fw, "relink_entity_faces", lambda limit=None: seen.update(limit=limit) or {})
    _run(monkeypatch, ["relink", "3"])
    assert seen == {"limit": 3}


def test_video_tracked_dispatch(monkeypatch):
    seen = {}
    monkeypatch.setattr(fw, "ingest_video_frames", lambda limit=20, tracked_only=False: seen.update(limit=limit, tracked=tracked_only) or {})
    _run(monkeypatch, ["video", "9", "tracked"])
    assert seen == {"limit": 9, "tracked": True}


def test_loop_dispatch(monkeypatch):
    seen = {}
    monkeypatch.setattr(fw, "loop", lambda batch, interval: seen.update(batch=batch, interval=interval))
    monkeypatch.setenv("FACE_WORKER_BATCH", "11")
    monkeypatch.setenv("FACE_WORKER_INTERVAL", "22")
    _run(monkeypatch, ["loop"])
    assert seen == {"batch": 11, "interval": 22}


@pytest.mark.parametrize("gone", [
    "src.face.discovery",
    "src.face.discovery.scanner",
    "src.face.main",
    "src.face.pipeline",
    "src.face.pipeline.processor",
])
def test_dead_modules_not_importable(gone):
    try:
        spec = importlib.util.find_spec(gone)
    except ModuleNotFoundError:  # parent package deleted too
        spec = None
    assert spec is None
