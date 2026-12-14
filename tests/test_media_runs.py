"""SPEC-08 v1: media stage-batch terminal records."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest

import src.pipeline.media_runs as media_runs
from src.pipeline.media_runs import record_media_run, stage_summary, status_for_stats

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)


def test_status_for_stats_matrix():
    assert status_for_stats({"processed": 3}) == "ok"
    assert status_for_stats({"processed": 0}) == "empty"
    assert status_for_stats({"scanned": 2}) == "ok"
    assert status_for_stats({"processed": 5, "skipped": "drive_unavailable"}) == "skipped"
    assert status_for_stats(None) == "failed"
    assert status_for_stats("nope") == "failed"


@pytest.mark.asyncio
async def test_decorator_records_ok_from_stats(monkeypatch):
    captured = {}

    async def fake_persist(stage, status, started_at, duration_ms, processed, succeeded, failed_items, error):
        captured.update(stage=stage, status=status, processed=processed, error=error)

    monkeypatch.setattr(media_runs, "_persist", fake_persist)

    @media_runs.media_stage("media_exif")
    async def fake_phase():
        return {"processed": 7, "succeeded": 6}

    out = await fake_phase()
    assert out == {"processed": 7, "succeeded": 6}
    assert captured["stage"] == "media_exif"
    assert captured["status"] == "ok"
    assert captured["processed"] == 7


@pytest.mark.asyncio
async def test_decorator_records_failed_and_reraises(monkeypatch):
    captured = {}

    async def fake_persist(stage, status, started_at, duration_ms, processed, succeeded, failed_items, error):
        captured.update(stage=stage, status=status, error=error)

    monkeypatch.setattr(media_runs, "_persist", fake_persist)

    @media_runs.media_stage("media_ocr")
    async def boom():
        raise RuntimeError("tesseract exploded")

    with pytest.raises(RuntimeError, match="tesseract exploded"):
        await boom()
    assert captured["status"] == "failed"
    assert "tesseract exploded" in captured["error"]


@pytest.mark.asyncio
async def test_record_and_summary_excludes_skipped():
    import asyncpg

    try:
        conn = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await conn.fetchval("SELECT 1")
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    stage = f"test_stage_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    try:
        for status in ("ok", "empty", "failed", "skipped"):
            await record_media_run(
                conn, stage=stage, status=status, started_at=now,
                duration_ms=12, processed=4,
            )
        summary = {r["stage"]: r for r in await stage_summary(conn, days=1)}
        row = summary[stage]
        assert row["eligible"] == 3  # skipped excluded
        assert row["completed"] == 2
        assert row["failed"] == 1
    finally:
        await conn.execute("DELETE FROM media_stage_runs WHERE stage = $1", stage)
        await conn.close()
