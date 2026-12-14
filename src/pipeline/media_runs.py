"""SPEC-08 v1: media stage-batch terminal records.

The @media_stage decorator wraps each media phase entry point and writes
one media_stage_runs row per invocation (ok/empty/failed/skipped from the
returned stats dict, or failed on exception). Recording failures are
logged and swallowed — a metrics write must never kill a media phase.
Per-artifact manifests and per-source fairness age are deferred (v1 is
batch-level; see specs SPEC-08).
"""
from __future__ import annotations

import functools
import logging
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

STATUSES = frozenset({"ok", "empty", "failed", "skipped"})

_INSERT_SQL = """
INSERT INTO media_stage_runs
    (stage, status, started_at, duration_ms, processed, succeeded, failed_items, error)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
"""


def _int_or_none(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(0, int(value))


def status_for_stats(stats) -> str:
    if not isinstance(stats, dict):
        return "failed"
    if stats.get("skipped"):
        return "skipped"
    processed = _int_or_none(stats.get("processed", stats.get("scanned")))
    return "empty" if not processed else "ok"


async def record_media_run(
    conn,
    *,
    stage: str,
    status: str,
    started_at: datetime,
    duration_ms: int,
    processed=None,
    succeeded=None,
    failed_items=None,
    error: str | None = None,
) -> None:
    if status not in STATUSES:
        raise ValueError(f"invalid media stage status: {status!r}")
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    await conn.execute(
        _INSERT_SQL,
        stage,
        status,
        started_at,
        max(0, int(duration_ms)),
        _int_or_none(processed),
        _int_or_none(succeeded),
        _int_or_none(failed_items),
        (error or "")[:500] or None,
    )


async def _persist(stage, status, started_at, duration_ms, processed, succeeded, failed_items, error):
    try:
        from src.db.connection import get_analyzer_pool

        pool = get_analyzer_pool()
        async with pool.acquire() as conn:
            await record_media_run(
                conn, stage=stage, status=status, started_at=started_at,
                duration_ms=duration_ms, processed=processed,
                succeeded=succeeded, failed_items=failed_items, error=error,
            )
    except Exception:
        logger.warning("media_stage_runs write failed for %s", stage, exc_info=True)


def media_stage(stage: str):
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            started_at = datetime.now(timezone.utc)
            t0 = time.monotonic()
            try:
                stats = await fn(*args, **kwargs)
            except Exception as e:
                await _persist(
                    stage, "failed", started_at,
                    int((time.monotonic() - t0) * 1000), None, None, None, str(e),
                )
                raise
            await _persist(
                stage,
                status_for_stats(stats),
                started_at,
                int((time.monotonic() - t0) * 1000),
                (stats.get("processed", stats.get("scanned")) if isinstance(stats, dict) else None),
                (stats.get("succeeded") if isinstance(stats, dict) else None),
                (stats.get("failed", stats.get("errors")) if isinstance(stats, dict) else None),
                None,
            )
            return stats

        return wrapper

    return deco


async def stage_summary(conn, *, days: int = 7) -> list[dict]:
    """Per-stage counts over the window; skipped rows are not eligible."""
    rows = await conn.fetch(
        """
        SELECT stage,
               count(*) FILTER (WHERE status <> 'skipped') AS eligible,
               count(*) FILTER (WHERE status IN ('ok', 'empty')) AS completed,
               count(*) FILTER (WHERE status = 'failed') AS failed,
               max(started_at) AS last_started_at
        FROM media_stage_runs
        WHERE started_at >= now() - ($1 || ' days')::interval
        GROUP BY stage
        ORDER BY stage
        """,
        str(int(days)),
    )
    return [
        {
            "stage": r["stage"],
            "eligible": int(r["eligible"] or 0),
            "completed": int(r["completed"] or 0),
            "failed": int(r["failed"] or 0),
            "last_started_at": r["last_started_at"],
        }
        for r in rows
    ]
