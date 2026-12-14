"""SPEC-04: source_run_status recorder + SLO summary."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest

from src.pipeline.source_runs import record_source_run, source_slo_summary

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)


class _FakeConn:
    def __init__(self):
        self.calls = []

    async def execute(self, sql, *args):
        self.calls.append((sql, args))


@pytest.mark.asyncio
async def test_record_source_run_passes_terminal_fields():
    conn = _FakeConn()
    started = datetime(2026, 12, 13, 12, 0, 0)  # naive -> must be made UTC-aware
    await record_source_run(
        conn, phase="timeline", source="telegram/message", status="ok",
        started_at=started, duration_ms=1500, processed=42, inserted=40,
    )
    assert len(conn.calls) == 1
    _, args = conn.calls[0]
    assert args[0:3] == ("timeline", "telegram/message", "ok")
    assert args[3].tzinfo is not None
    assert args[4:] == (1500, 42, 40, None, None)  # duration, processed, inserted, rss_mb, error


@pytest.mark.asyncio
async def test_record_source_run_rejects_unknown_status_and_truncates_error():
    conn = _FakeConn()
    with pytest.raises(ValueError):
        await record_source_run(
            conn, phase="timeline", source="x/y", status="running",
            started_at=datetime.now(timezone.utc), duration_ms=1,
        )
    await record_source_run(
        conn, phase="timeline", source="x/y", status="failed",
        started_at=datetime.now(timezone.utc), duration_ms=-5,
        error="e" * 900,
    )
    args = conn.calls[0][1]
    assert args[4] == 0  # negative duration clamped
    assert len(args[8]) == 500


@pytest.mark.asyncio
async def test_source_slo_summary_excludes_skipped():
    import asyncpg

    try:
        conn = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await conn.fetchval("SELECT 1")
    except Exception:
        pytest.skip("Analyzer DB not reachable")
    phase = f"test_slo_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    try:
        for status in ("ok", "ok", "failed", "budget_truncated", "skipped"):
            await record_source_run(
                conn, phase=phase, source="telegram/message", status=status,
                started_at=now, duration_ms=10, processed=5,
            )
        await record_source_run(
            conn, phase=phase, source="x/post", status="empty",
            started_at=now, duration_ms=3,
        )
        summary = {r["source"]: r for r in await source_slo_summary(conn, phase=phase, days=1)}
        tg = summary["telegram/message"]
        assert tg["eligible"] == 4  # skipped excluded
        assert tg["completed"] == 2
        assert tg["truncated"] == 1 and tg["failed"] == 1
        assert tg["completion_rate"] == 0.5
        assert summary["x/post"]["completion_rate"] == 1.0
    finally:
        await conn.execute("DELETE FROM source_run_status WHERE phase = $1", phase)
        await conn.close()


@pytest.mark.asyncio
async def test_rollup_slo_day_persists_and_is_idempotent():
    import asyncpg

    from src.pipeline.source_runs import rollup_slo_day

    try:
        conn = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await conn.fetchval("SELECT 1")
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    phase = f"test_rollup_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    try:
        for status in ("ok", "failed", "skipped"):
            await record_source_run(
                conn, phase=phase, source="telegram/message", status=status,
                started_at=now, duration_ms=5, processed=2,
            )
        await rollup_slo_day(conn, now.date())
        row = await conn.fetchrow(
            "SELECT eligible, completed, truncated, failed FROM slo_daily WHERE phase=$1 AND source='telegram/message'",
            phase,
        )
        assert row is not None
        assert (row["eligible"], row["completed"], row["failed"]) == (2, 1, 1)
        await rollup_slo_day(conn, now.date())  # idempotent re-roll
        count = await conn.fetchval("SELECT count(*) FROM slo_daily WHERE phase=$1", phase)
        assert count == 1
    finally:
        await conn.execute("DELETE FROM slo_daily WHERE phase = $1", phase)
        await conn.execute("DELETE FROM source_run_status WHERE phase = $1", phase)
        await conn.close()
