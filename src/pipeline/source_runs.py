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
    (phase, source, status, started_at, duration_ms, processed, inserted, rss_mb, error)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
"""


def self_rss_mb() -> float | None:
    """Current process RSS in MiB from /proc/self/status (None if unavailable)."""
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None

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
    rss_mb: float | None = None,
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
        (round(float(rss_mb), 1) if rss_mb is not None else None),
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


async def rollup_slo_day(conn, day) -> int:
    """Aggregate one day (date or datetime) of source_run_status into slo_daily.

    Idempotent (upsert by PK). Returns number of source rows rolled up.
    Skipped rows are ineligible and excluded from every count.
    """
    result = await conn.execute(
        """
        INSERT INTO slo_daily (day, phase, source, eligible, completed, truncated, failed)
        SELECT ($1::date), phase, source,
               count(*) FILTER (WHERE status = ANY($2::text[])),
               count(*) FILTER (WHERE status IN ('ok', 'empty')),
               count(*) FILTER (WHERE status = 'budget_truncated'),
               count(*) FILTER (WHERE status = 'failed')
        FROM source_run_status
        WHERE started_at >= ($1::date)::timestamptz
          AND started_at < (($1::date) + interval '1 day')::timestamptz
        GROUP BY phase, source
        ON CONFLICT (day, phase, source) DO UPDATE SET
            eligible = EXCLUDED.eligible,
            completed = EXCLUDED.completed,
            truncated = EXCLUDED.truncated,
            failed = EXCLUDED.failed,
            updated_at = NOW()
        """,
        day,
        list(ELIGIBLE_STATUSES),
    )
    try:
        return int(str(result).rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return 0
