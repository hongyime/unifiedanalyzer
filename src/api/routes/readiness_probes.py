"""Readiness probe helpers split from readiness.py (T05)."""
from __future__ import annotations

import os
import asyncio
import logging
from contextvars import ContextVar
from typing import Any

from src.api.probe_deadline import with_deadline

logger = logging.getLogger(__name__)
_primary_health_snapshot: ContextVar[dict[str, Any] | None] = ContextVar(
    "primary_readiness_health_snapshot", default=None,
)


async def _health_status() -> dict[str, Any]:
    return await _health_status_fast_fallback(None, 0.0)


async def _health_status_fast_fallback(original_error: Exception | None, timeout_seconds: float) -> dict[str, Any]:
    """Build the critical readiness health surface with smaller independent queries.

    The full health endpoint intentionally includes broad operator evidence. Under
    DB/browser load it can exceed the readiness budget even when the individual
    proof surfaces are healthy. This fallback keeps true failures visible while
    avoiding a false critical-red page caused only by one slow fan-out.
    """
    from src.api.routes.health import (
        _face_processing_health,
        _run_freshness,
        _supabase_export_health,
        audit_face_bridge_collisions,
    )
    from src.db.connection import get_analyzer_pool, get_collector_pool

    status: dict[str, Any] = {
        "status": "degraded",
        "analyzer_db": "unknown",
        "collector_db": "unknown",
        "scheduler_freshness": {"incremental": {}, "full_resolution": {}},
        "supabase_export": {},
        "last_backup_run": {},
        "decision_log": {},
        "face_bridge_audit": {},
        "face_processing": {},
        "fallback": "fast_health" if original_error is not None else "critical_health",
        "primary_error": f"{original_error.__class__.__name__}: {original_error}" if original_error is not None else None,
        "timeout_seconds": timeout_seconds,
    }

    snapshot = _primary_health_snapshot.get()
    if snapshot is not None:
        snapshot.update(status)
        status = snapshot

    async def analyzer_slice() -> None:
        pool = get_analyzer_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
            status["analyzer_db"] = "connected"

            heartbeat_stale_seconds = _env_int_local(
                "ANALYZER_HEALTH_RUNNING_RUN_HEARTBEAT_STALE_MINUTES",
                _env_int_local("STALE_RUN_HEARTBEAT_MINUTES", 90, minimum=1),
                minimum=1,
            ) * 60
            incremental_interval_seconds = _env_int_local("INCREMENTAL_RUN_INTERVAL_MINUTES", 60, minimum=1) * 60
            full_interval_seconds = _env_int_local("FULL_RESOLUTION_INTERVAL_HOURS", 12, minimum=1) * 3600
            incremental_stale_seconds = _env_int_local(
                "ANALYZER_HEALTH_INCREMENTAL_STALE_MINUTES",
                max(180, _env_int_local("INCREMENTAL_RUN_INTERVAL_MINUTES", 60, minimum=1) * 3),
                minimum=1,
            ) * 60
            full_stale_seconds = _env_int_local(
                "ANALYZER_HEALTH_FULL_RESOLUTION_STALE_HOURS",
                max(24, _env_int_local("FULL_RESOLUTION_INTERVAL_HOURS", 12, minimum=1) * 2),
                minimum=1,
            ) * 3600
            inc = await _run_freshness(
                conn,
                "incremental",
                completed_stale_after_seconds=max(incremental_stale_seconds, incremental_interval_seconds),
                heartbeat_stale_after_seconds=heartbeat_stale_seconds,
            )
            status["scheduler_freshness"]["incremental"] = inc
            full = await _run_freshness(
                conn,
                "full_resolution",
                completed_stale_after_seconds=max(full_stale_seconds, full_interval_seconds),
                heartbeat_stale_after_seconds=heartbeat_stale_seconds,
            )
            status["scheduler_freshness"]["full_resolution"] = full
            status["supabase_export"] = await _supabase_export_health(conn)

            try:
                backup = await conn.fetchrow(
                    """
                    SELECT status, kinds, started_at, finished_at, path, size_bytes,
                           deleted_count, restore_validation, error_message
                    FROM analyzer_backup_runs
                    WHERE status = 'failed'
                       OR (status = 'success' AND path IS NOT NULL)
                    ORDER BY started_at DESC
                    LIMIT 1
                    """
                )
            except Exception:
                backup = None
            if backup:
                status["last_backup_run"] = {
                    "status": backup["status"],
                    "kinds": list(backup["kinds"] or []),
                    "started_at": backup["started_at"].isoformat() if backup["started_at"] else None,
                    "finished_at": backup["finished_at"].isoformat() if backup["finished_at"] else None,
                    "path": backup["path"],
                    "size_bytes": backup["size_bytes"],
                    "deleted_count": backup["deleted_count"],
                    "restore_validation": backup["restore_validation"],
                    "error_message": backup["error_message"],
                }

            try:
                decision_log = await conn.fetchrow(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE decision_jsonl_written_at IS NULL)::int AS pending_jsonl,
                        COUNT(*) FILTER (WHERE decision_jsonl_error IS NOT NULL)::int AS jsonl_errors,
                        MAX(decision_jsonl_written_at) AS latest_jsonl_written_at,
                        MAX(created_at) FILTER (WHERE decision_jsonl_error IS NOT NULL) AS latest_jsonl_error_at
                    FROM audit_log
                    """
                )
            except Exception:
                logger.exception("decision_log health query failed")
                decision_log = None
            if decision_log:
                status["decision_log"] = {
                    "pending_jsonl": int(decision_log["pending_jsonl"] or 0),
                    "jsonl_errors": int(decision_log["jsonl_errors"] or 0),
                    "latest_jsonl_written_at": (
                        decision_log["latest_jsonl_written_at"].isoformat()
                        if decision_log["latest_jsonl_written_at"]
                        else None
                    ),
                    "latest_jsonl_error_at": (
                        decision_log["latest_jsonl_error_at"].isoformat()
                        if decision_log["latest_jsonl_error_at"]
                        else None
                    ),
                }

    async def face_audit_slice() -> None:
        async with get_analyzer_pool().acquire() as conn:
            status["face_bridge_audit"] = await audit_face_bridge_collisions(conn, sample_limit=5)

    async def face_processing_slice() -> None:
        async with get_analyzer_pool().acquire() as conn:
            status["face_processing"] = await _face_processing_health(conn)

    async def collector_slice() -> None:
        pool = get_collector_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
            status["collector_db"] = "connected"

    try:
        fallback_timeout = float(os.getenv("ANALYZER_READINESS_HEALTH_FALLBACK_TIMEOUT_SECONDS", "35"))
        if fallback_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        fallback_timeout = 35.0
    if original_error is None:
        try:
            primary_timeout = min(
                float(os.getenv("ANALYZER_READINESS_HEALTH_TIMEOUT_SECONDS", "20")),
                float(os.getenv("ANALYZER_READINESS_TOTAL_BUDGET_SECONDS", "40")),
            )
            if primary_timeout <= 0:
                raise ValueError
        except (TypeError, ValueError):
            primary_timeout = 20.0
        fallback_timeout = min(fallback_timeout, primary_timeout * 0.9)
    results = await asyncio.gather(
        with_deadline(analyzer_slice, timeout=fallback_timeout),
        with_deadline(collector_slice, timeout=min(fallback_timeout, 10.0)),
        with_deadline(face_audit_slice, timeout=fallback_timeout),
        with_deadline(face_processing_slice, timeout=fallback_timeout),
        return_exceptions=True,
    )
    errors = [
        f"{name}: {item.__class__.__name__}: {item}"
        for name, item in zip(("analyzer", "collector", "face_audit", "face_processing"), results)
        if isinstance(item, Exception)
    ]
    if errors:
        status["fallback_errors"] = errors
    if (
        status.get("analyzer_db") == "connected"
        and status.get("collector_db") == "connected"
        and _scheduler_progress_ok(
            (status.get("scheduler_freshness") or {}).get("incremental") or {},
            (status.get("scheduler_freshness") or {}).get("full_resolution") or {},
        )
        and (status.get("supabase_export") or {}).get("ok") is True
        and (status.get("face_bridge_audit") or {}).get("ok") is True
        and (status.get("face_processing") or {}).get("ok") is True
    ):
        status["status"] = "ok"
    return status


def _env_int_local(name: str, default: int, *, minimum: int | None = None) -> int:
    try:
        value = int(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        value = default
    if minimum is not None:
        value = max(minimum, value)
    return value


async def _collector_status() -> dict[str, Any]:
    from src.api.routes.collector_health import collector_production_status

    return await collector_production_status()


async def _collector_status_fallback() -> dict[str, Any]:
    from src.api.routes.collector_health import (
        _collector_cookie_vault_url,
        _collector_production_summary,
        _fetch_browser_yield_rolling_60m,
        _fetch_collector_absolute_endpoint,
        _fetch_collector_dashboard_endpoint,
    )

    try:
        timeout = float(os.getenv("ANALYZER_READINESS_COLLECTOR_FALLBACK_TIMEOUT_SECONDS", "25"))
        if timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        timeout = 12.0
    dashboard_health, source_matrix, cookie_vault, rolling_yield = await asyncio.gather(
        _fetch_collector_dashboard_endpoint("/health?include_sources=true", timeout=timeout),
        _fetch_collector_dashboard_endpoint("/collectors/source-matrix", timeout=timeout),
        _fetch_collector_absolute_endpoint(
            _collector_cookie_vault_url() + "/health",
            timeout=min(timeout, 5.0),
        ),
        _fetch_browser_yield_rolling_60m(),
    )
    surfaces = {
        "dashboard_health": dashboard_health,
        "source_matrix": source_matrix,
        "browser_cookie_vault": cookie_vault,
        "browser_yield_rolling_60m": {
            "reachable": True,
            "available": True,
            "payload": rolling_yield,
        },
    }
    reachable = sum(1 for item in surfaces.values() if item.get("reachable"))
    return {
        "collector_dashboard": "ok" if reachable else "unreachable",
        "surfaces": surfaces,
        "summary": _collector_production_summary(surfaces),
        "proof_path": "fallback_dashboard_health",
    }


async def _supabase_remote_readback_status() -> dict[str, Any]:
    from src.api.routes.export import _supabase_remote_readback
    from src.pipeline.indicator_export import supabase_export_config

    return await _supabase_remote_readback(supabase_export_config())


async def _data_quality_ledger_status() -> dict[str, Any]:
    from src.api.routes.data_quality import data_quality_ledger

    return await data_quality_ledger()


def _cached_data_quality_ledger_status() -> dict[str, Any] | None:
    from src.api.routes.data_quality import cached_data_quality_ledger

    return cached_data_quality_ledger()


async def _collector_action_queue_status() -> dict[str, Any]:
    from src.api.routes.collector_health import _fetch_collector_dashboard_endpoint

    return await _fetch_collector_dashboard_endpoint(
        "/collectors/action-queue?status=open&limit=20",
        timeout=float(os.getenv("ANALYZER_READINESS_ACTION_QUEUE_TIMEOUT_SECONDS", "25")),
    )

USER_STORIES: dict[str, dict[str, str]] = {
    "databases_connected": {
        "actor": "operator",
        "story": "I can trust the system is reading both Analyzer and Collector state before it reports production status.",
        "value": "Prevents green production checks that are based on partial or missing database evidence.",
        "proves": "Analyzer and Collector database pools are connected.",
    },
    "scheduler_self_healing": {
        "actor": "operator",
        "story": "I can leave Analyzer running and know scheduled jobs are still making forward progress.",
        "value": "Detects stuck incremental or full-resolution analysis before downstream outputs go stale.",
        "proves": "Incremental and full-resolution runs have fresh completion or a fresh active heartbeat.",
    },
    "supabase_populated": {
        "actor": "analyst",
        "story": "I can consume compact Analyzer indicators from Supabase without receiving a raw Collector mirror.",
        "value": "Confirms the Supabase product path is populated, drained, remotely readable, and privacy-bounded.",
        "proves": "Local export is ok, backlog is zero, remote row count covers retained exported rows, and raw_mirror is false.",
    },
    "backup_restorable": {
        "actor": "operator",
        "story": "I can recover from data loss using a backup that has restore proof.",
        "value": "Avoids relying on dump files that were written but never validated.",
        "proves": "Latest backup completed successfully and passed restore-list validation.",
    },
    "decision_log_durable": {
        "actor": "operator",
        "story": "I can audit durable decisions after restarts or crashes.",
        "value": "Keeps operational decisions from being trapped only in transient DB state.",
        "proves": "Decision-log JSONL pending and error counts are zero.",
    },
    "face_identity_safety": {
        "actor": "analyst",
        "story": "I can use face and identity links without silent hard collisions.",
        "value": "Protects identity-truth workflows from unsafe automatic merges.",
        "proves": "Face bridge audit reports no face/entity or cluster/entity hard collisions.",
    },
    "face_processing_fresh": {
        "actor": "analyst",
        "story": "I can rely on recent image evidence being indexed, not just historical face data.",
        "value": "Shows the face worker is currently useful for new media.",
        "proves": "Face processing reports fresh indexed image evidence.",
    },
    "collector_production_surfaces": {
        "actor": "operator",
        "story": "I can tell that Collector is reachable, authenticated, ingesting, and not hiding hard source failures.",
        "value": "Combines dashboard, browser, cookie-vault, quota, pacing, and realtime health into one critical gate.",
        "proves": "Collector surfaces are reachable, hard issues are zero, browser ingest is active, cookie vault is ok, and realtime has no hard failures.",
    },
    "collector_hourly_yield_floor": {
        "actor": "operator",
        "story": "I can see when browser-managed sources are alive but not producing enough useful output.",
        "value": "Turns silent low-yield collection into visible operator pressure without failing critical readiness during rate limits.",
        "proves": "Monitored sources meet the rolling useful-output floor or are explicitly exempt due current pressure.",
    },
    "collector_action_queue_visible": {
        "actor": "operator",
        "story": "I can see open Collector repair, auth, pressure, and target-starved actions on the production readiness page.",
        "value": "Prevents readiness from looking complete while Collector has unresolved operator work.",
        "proves": "The Collector action queue is reachable and reports zero open actions, or exposes the open actions as readiness work.",
    },
    "data_quality_ledger": {
        "actor": "analyst",
        "story": "I can see whether raw Collector signals become Analyzer timeline, media, text, or Supabase value.",
        "value": "Protects the product from collecting data that never turns into user-visible intelligence.",
        "proves": "Ledger has no source gaps across the configured lookback.",
    },
    "analyst_workflows_available": {
        "actor": "analyst",
        "story": "I can open entity review, triage, and case workflows after production readiness is green.",
        "value": "Makes readiness prove the usable analyst app, not only background jobs and data pipes.",
        "proves": "Core analyst API routes are mounted before the SPA fallback and available in the live app.",
    },
    "analyst_value_path_proven": {
        "actor": "analyst",
        "story": "I can review a candidate, rely on durable decision provenance, save evidence into a case, and export a dossier.",
        "value": "Prevents a green production page from hiding an analyst app that has data but no usable investigation workflow.",
        "proves": "There is review work, durable audit-log decision evidence, at least one case item, and a case export path.",
    },
}


def _scheduler_progress_ok(incremental: dict[str, Any], full: dict[str, Any]) -> bool:
    if bool(incremental.get("ok")) and bool(full.get("ok")):
        return True
    full_fresh_or_running = bool(full.get("ok")) and str(full.get("state") or "").lower() in {"fresh", "running"}
    incremental_only_stale = (
        not bool(incremental.get("ok"))
        and str(incremental.get("state") or "").lower() == "stale"
        and not incremental.get("running_error")
    )
    return full_fresh_or_running and incremental_only_stale


