"""Watch-item monitor (loop mode): one-shot checks with PASS/WATCH/FAIL lines.

Checks (read-only):
- enrichment probe outcomes since the classifier/RSS fix (2026-12-14 15:35Z):
  FAIL-shape if error+rate_limited dominate once >=5 post-fix jobs exist.
- facebook timeline source: last 10 source_run_status rows (failures are the
  dup-key bug fixed 2026-12-14; new failures after that = regression).
- phase failures (7d) from run_phase_status via /api/metrics text.
- readiness degraded checks via /api/production/readiness (informational;
  collector-side and accepted-off items listed, not failed).

Exit code: 1 if any FAIL, else 0. Run in scheduler container:
    python3 -m src.pipeline.monitor_watch
Host cron (every 30m) appends to the seagate monitor.log.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.request
from datetime import datetime, timezone

# Enrichment classify/RSS fixes loaded at the 02:15Z Dec-15 scheduler restart.
FIX_DEPLOYED_AT = datetime(2026, 12, 15, 2, 15, tzinfo=timezone.utc)
API_BASE = os.getenv("ANALYZER_API_URL", "http://analyzer:8002/api")


async def _db_checks(conn) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []

    rows = await conn.fetch(
        """
        SELECT kind, outcome_class, count(*) AS n
        FROM enrichment_jobs
        WHERE created_at >= $1::timestamptz
        GROUP BY kind, outcome_class
        """
    ,
        FIX_DEPLOYED_AT,
    )
    by_kind: dict[str, dict[str, int]] = {}
    for r in rows:
        by_kind.setdefault(r["kind"], {})[r["outcome_class"]] = int(r["n"])
    for kind in ("holehe_email", "sherlock_username"):
        if kind not in by_kind:
            results.append((kind, "EMPTY", "no post-fix jobs yet"))
    for kind in sorted(by_kind):
        c = by_kind[kind]
        good = c.get("hit", 0) + c.get("miss", 0)
        bad = c.get("error", 0) + c.get("rate_limited", 0) + c.get("timeout", 0)
        total = good + bad
        if total == 0:
            results.append((kind, "EMPTY", "no post-fix jobs yet"))
        elif bad > good:
            results.append((kind, "WATCH", f"good={good} bad={bad} {c}"))
        else:
            results.append((kind, "PASS", f"good={good} bad={bad} {c}"))

    fb = await conn.fetch(
        """
        SELECT status, count(*) AS n FROM (
            SELECT status FROM source_run_status
            WHERE source LIKE 'facebook%' ORDER BY started_at DESC LIMIT 10
        ) recent GROUP BY status
        """
    )
    fb_counts = {r["status"]: int(r["n"]) for r in fb}
    fb_recent_failed = await conn.fetchval(
        """
        SELECT count(*) FROM source_run_status
        WHERE source LIKE 'facebook%' AND status = 'failed' AND started_at >= $1::timestamptz
        """,
        FIX_DEPLOYED_AT,
    )
    if int(fb_recent_failed or 0) > 0:
        results.append(("facebook_timeline", "FAIL", f"post-fix failures={fb_recent_failed} last10={fb_counts}"))
    elif fb_counts.get("ok", 0) > 0:
        results.append(("facebook_timeline", "PASS", f"last10={fb_counts}"))
    else:
        results.append(("facebook_timeline", "EMPTY", f"last10={fb_counts}"))

    phase_rows = await conn.fetch(
        """
        SELECT phase, count(*) AS n FROM run_phase_status
        WHERE status = 'failed' AND created_at >= NOW() - interval '7 days'
        GROUP BY phase ORDER BY n DESC
        """
    )
    if phase_rows:
        detail = ", ".join(f"{r['phase']}={r['n']}" for r in phase_rows)
        results.append(("phase_failures_7d", "WATCH", detail))
    else:
        results.append(("phase_failures_7d", "PASS", "no failed phases in 7d"))
    return results


def _readiness_degraded() -> list[str]:
    try:
        with urllib.request.urlopen(f"{API_BASE}/production/readiness", timeout=60) as resp:
            data = json.loads(resp.read() or b"{}")
        return [c.get("id", "?") for c in data.get("checks", []) if not c.get("ok")]
    except Exception as e:  # noqa: BLE001 - monitor must report, not crash
        return [f"readiness_unreachable:{type(e).__name__}"]


async def _main() -> int:
    from src.db.connection import close_pools, get_analyzer_pool, init_pools

    await init_pools(apply_schema_ddl=False)
    try:
        pool = get_analyzer_pool()
        async with pool.acquire() as conn:
            results = await _db_checks(conn)
    finally:
        await close_pools()
    degraded = _readiness_degraded()
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [f"[{stamp}] monitor"]
    for name, level, detail in results:
        lines.append(f"{level:5} {name}: {detail}")
    lines.append(f"INFO  readiness_degraded: {', '.join(degraded) if degraded else 'none'}")
    print("\n".join(lines))
    return 1 if any(level == "FAIL" for _, level, _ in results) else 0


def main() -> None:
    raise SystemExit(asyncio.run(_main()))


if __name__ == "__main__":
    main()
