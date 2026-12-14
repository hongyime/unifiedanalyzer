"""SPEC-12: /api/metrics source-SLO gauges + label escaping."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest

from src.api.routes.metrics import _escape_label, _line

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)


def test_label_escaping():
    assert _escape_label('a"b\\c\nd') == 'a\\"b\\\\c\\nd'
    assert _line("m", 1, {"source": 'x"y'}) == 'm{source="x\\"y"} 1'
    assert _line("m", 2) == "m 2"


@pytest.mark.asyncio
async def test_metrics_includes_source_slo_gauges():
    import asyncpg

    from src.db.connection import close_pools, init_pools
    from src.pipeline.source_runs import record_source_run

    try:
        probe = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await probe.fetchval("SELECT 1")
        await probe.close()
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    from src.api.routes.metrics import metrics

    phase = f"test_metrics_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)
    await init_pools(apply_schema_ddl=False)
    try:
        from src.db.connection import get_analyzer_pool

        pool = get_analyzer_pool()
        async with pool.acquire() as conn:
            for status in ("ok", "failed", "skipped"):
                await record_source_run(
                    conn, phase="timeline", source=f"testsrc/{phase}",
                    status=status, started_at=now, duration_ms=5, processed=2,
                )
            await conn.execute(
                "INSERT INTO run_phase_status (run_type, phase, status) VALUES ('incremental', $1, 'failed')",
                f"testphase_{phase}",
            )
        body = (await metrics()).body.decode()
        assert f'analyzer_source_completion_rate{{source="testsrc/{phase}"}} 0.5' in body
        assert f'analyzer_source_failed_total{{source="testsrc/{phase}"}} 1' in body
        assert f'analyzer_phase_failures_7d{{phase="testphase_{phase}"}} 1' in body
        assert "analyzer_db_up 1" in body
    finally:
        pool = get_analyzer_pool()
        async with pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM source_run_status WHERE source = $1", f"testsrc/{phase}"
            )
            await conn.execute(
                "DELETE FROM run_phase_status WHERE phase = $1", f"testphase_{phase}"
            )
        await close_pools()
