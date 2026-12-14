"""SPEC-04: per-source terminal run records + SLO summary.

One record per (phase-run x source): the timeline builder used to only keep
in-memory per-run stats, so a source silently starving (the Sept-2026 bug)
left no durable trace. Records live in `source_run_status`; completion SLOs
exclude `skipped` (explicitly ineligible, e.g. skip_sources) runs.
"""
from __future__ import annotations

from datetime import datetime, timezone

TERMINAL_STATUSES = frozenset({"ok", "empty", "budget_truncated", "failed", "skipped"})
ELIGIBLE_STATUSES = ("ok", "empty", "budget_truncated", "failed")

_INSERT_SQL = """
INSERT INTO source_run_status
    (phase, source, status, started_at, duration_ms, processed, inserted, error)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
"""

_SLO_SQL = """
SELECT source,
       count(*) FILTER (WHERE status = ANY($2::text[])) AS eligible,
       count(*) FILTER (WHERE status IN ('ok', 'empty')) AS completed,
       count(*) FILTER (WHERE status = 'budget_truncated') AS truncated,
       count(*) FILTER (WHERE status = 'failed') AS failed,
       max(started_at) AS last_started_at,
       bool_or(status = 'failed') AS ever_failed
FROM source_run_status
WHERE phase = $1 AND started_at >= now() - ($3 || ' days')::interval
GROUP BY source
ORDER BY source
"""


async def record_source_run(
    conn,
    *,
    phase: str,
    source: str,
    status: str,
    started_at: datetime,
    duration_ms: int,
    processed: int = 0,
    inserted: int = 0,
    error: str | None = None,
) -> None:
    if status not in TERMINAL_STATUSES:
        raise ValueError(f"invalid source-run status: {status!r}")
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=timezone.utc)
    await conn.execute(
        _INSERT_SQL,
        phase,
        source,
        status,
        started_at,
        max(0, int(duration_ms)),
        max(0, int(processed)),
        max(0, int(inserted)),
        (error or "")[:500] or None,
    )


async def source_slo_summary(conn, *, phase: str = "timeline", days: int = 30) -> list[dict]:
    """Per-source completion over the window; `skipped` rows are ineligible."""
    rows = await conn.fetch(_SLO_SQL, phase, list(ELIGIBLE_STATUSES), str(int(days)))
    out = []
    for r in rows:
        eligible = int(r["eligible"] or 0)
        completed = int(r["completed"] or 0)
        out.append(
            {
                "source": r["source"],
                "eligible": eligible,
                "completed": completed,
                "truncated": int(r["truncated"] or 0),
                "failed": int(r["failed"] or 0),
                "completion_rate": (completed / eligible) if eligible else None,
                "last_started_at": r["last_started_at"],
                "ever_failed": bool(r["ever_failed"]),
            }
        )
    return out
