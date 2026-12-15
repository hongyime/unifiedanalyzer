"""Production readiness surface tied to operator user stories."""
from __future__ import annotations

import os
import asyncio
import logging
import time
from contextvars import ContextVar
from functools import partial
from typing import Any

from fastapi import APIRouter, Request
from fastapi.routing import iter_route_contexts
from src.api.probe_deadline import with_deadline

router = APIRouter(tags=["readiness"])
logger = logging.getLogger(__name__)
_primary_health_snapshot: ContextVar[dict[str, Any] | None] = ContextVar(
    "primary_readiness_health_snapshot", default=None,
)


from src.api.routes.readiness_probes import USER_STORIES  # noqa: E402,F401



from src.api.routes.readiness_probes import (  # noqa: E402,F401
    _cached_data_quality_ledger_status,
    _collector_action_queue_status,
    _collector_status,
    _collector_status_fallback,
    _data_quality_ledger_status,
    _env_int_local,
    _health_status,
    _health_status_fast_fallback,
    _primary_health_snapshot,
    _scheduler_progress_ok,
    _supabase_remote_readback_status,
)
from src.api.routes.readiness_analyst import (  # noqa: E402,F401
    _analyst_value_path_status,
    _analyst_workflow_http_probe,
    _analyst_workflow_status,
)
from src.api.routes.readiness_collector import (  # noqa: E402,F401
    _check,
    _collector_hourly_yield_report,
    _collector_summary_ok,
    _ok,
    _supabase_populated_ok,
)

async def _health_status_retry_after_timeout(original_error: Exception, timeout_seconds: float) -> dict[str, Any] | None:
    if not isinstance(original_error, asyncio.TimeoutError):
        return None
    if str(original_error):
        return None
    try:
        retry_timeout = float(os.getenv("ANALYZER_READINESS_HEALTH_RETRY_TIMEOUT_SECONDS", "90"))
        if retry_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        retry_timeout = 90.0
    if retry_timeout <= timeout_seconds:
        return None
    health = await with_deadline(_health_status, timeout=retry_timeout)
    if isinstance(health, dict):
        health = dict(health)
        health["fallback"] = "isolated_health_retry"
        health["primary_error"] = f"{original_error.__class__.__name__}: {original_error}"
        health["timeout_seconds"] = timeout_seconds
        health["retry_timeout_seconds"] = retry_timeout
    return health


async def _collector_status_retry_after_timeout(
    original_error: Exception,
    timeout_seconds: float,
) -> dict[str, Any] | None:
    if not isinstance(original_error, asyncio.TimeoutError):
        return None
    if str(original_error):
        return None
    try:
        retry_timeout = float(os.getenv("ANALYZER_READINESS_COLLECTOR_RETRY_TIMEOUT_SECONDS", "90"))
        if retry_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        retry_timeout = 90.0
    if retry_timeout <= timeout_seconds:
        return None
    collector_status = await with_deadline(_collector_status, timeout=retry_timeout)
    if isinstance(collector_status, dict):
        collector_status = dict(collector_status)
        summary = dict(collector_status.get("summary") or {})
        summary["primary_error"] = f"{original_error.__class__.__name__}: {original_error}"
        summary["retry_timeout_seconds"] = retry_timeout
        collector_status["summary"] = summary
        collector_status["proof_path"] = "isolated_collector_retry"
    return collector_status


def build_readiness_report(
    health: dict[str, Any],
    collector_status: dict[str, Any],
    data_quality: dict[str, Any] | None = None,
    collector_actions: dict[str, Any] | None = None,
    analyst_workflows: dict[str, Any] | None = None,
    analyst_value_path: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Map live health surfaces to production user-story checks."""
    scheduler = health.get("scheduler_freshness") or {}
    incremental = scheduler.get("incremental") or {}
    full = scheduler.get("full_resolution") or {}
    supabase = health.get("supabase_export") or {}
    supabase_remote = supabase.get("remote_readback") or {}
    backup = health.get("last_backup_run") or {}
    decision_log = health.get("decision_log") or {}
    face_audit = health.get("face_bridge_audit") or {}
    face_processing = health.get("face_processing") or {}
    collector_summary = collector_status.get("summary") or {}
    if collector_actions is None:
        collector_actions = {"reachable": True, "payload": {"status": "ok", "count": 0, "actions": []}}
    action_payload = (collector_actions or {}).get("payload") if isinstance(collector_actions, dict) else None
    if not isinstance(action_payload, dict):
        action_payload = collector_actions or {}
    action_reachable = bool((collector_actions or {}).get("reachable", True)) if isinstance(collector_actions, dict) else False
    open_actions = action_payload.get("actions") if isinstance(action_payload.get("actions"), list) else []
    open_action_count = int(action_payload.get("count") or len(open_actions) or 0)
    analyst_workflows = analyst_workflows or {
        "ok": True,
        "missing": [],
        "mounted": ["/api/entities", "/api/review/candidates", "/api/triage", "/api/cases"],
    }
    analyst_value_path = analyst_value_path or {
        "ok": True,
        "proof": "not_provided",
        "incomplete_steps": [],
        "steps": {
            "review_candidate": {"ok": True},
            "durable_decision": {"ok": True},
            "case_item": {"ok": True},
            "case_export": {"ok": True},
        },
    }
    hourly_yield = _collector_hourly_yield_report(collector_summary)
    scheduler_ok = _scheduler_progress_ok(incremental, full)

    checks = [
        _check(
            check_id="databases_connected",
            title="Analyzer and Collector databases are reachable",
            ok=_ok(health.get("analyzer_db")) and _ok(health.get("collector_db")),
            detail="Both database pools must be usable before production workflows can be trusted.",
            evidence={
                "analyzer_db": health.get("analyzer_db"),
                "collector_db": health.get("collector_db"),
                "error": health.get("error"),
                "error_component": health.get("error_component"),
                "timeout_seconds": health.get("timeout_seconds"),
            },
        ),
        _check(
            check_id="scheduler_self_healing",
            title="Scheduler has fresh production progress",
            ok=scheduler_ok,
            detail="Incremental and full-resolution runs must have recent completion or fresh heartbeat.",
            evidence={
                "incremental": incremental,
                "full_resolution": full,
            },
        ),
        _check(
            check_id="supabase_populated",
            title="Analyzer is populating Supabase with compact indicators",
            ok=_supabase_populated_ok(supabase, supabase_remote),
            detail="Supabase export must be drained, remotely readable, populated, and limited to normalized indicators.",
            evidence=supabase,
        ),
        _check(
            check_id="backup_restorable",
            title="Analyzer backup has restorable dump proof",
            ok=backup.get("status") == "success" and str(backup.get("restore_validation") or "").startswith("passed"),
            detail="Latest actionable backup must complete and pass restore-list validation.",
            evidence=backup,
        ),
        _check(
            check_id="decision_log_durable",
            title="Decision log has no pending or failed JSONL writes",
            ok=decision_log.get("pending_jsonl") == 0 and decision_log.get("jsonl_errors") == 0,
            detail="Durable decisions must not be stuck in DB-only state.",
            evidence=decision_log,
        ),
        _check(
            check_id="face_identity_safety",
            title="Face bridge has no hard identity collisions",
            ok=face_audit.get("ok") is True,
            detail="Face identity links must not contain direct face/entity or cluster/entity collisions.",
            evidence={
                "available": face_audit.get("available"),
                "ok": face_audit.get("ok"),
                "face_entity_collisions": face_audit.get("face_entity_collisions"),
                "cluster_entity_collisions": face_audit.get("cluster_entity_collisions"),
                "contested_cluster_count": face_audit.get("contested_cluster_count"),
            },
        ),
        _check(
            check_id="face_processing_fresh",
            title="Face worker is producing recent indexed image evidence",
            ok=face_processing.get("ok") is True,
            detail="Face processing should have indexed images recently enough to prove the worker is not only historically populated.",
            evidence=face_processing,
        ),
        _check(
            check_id="collector_production_surfaces",
            title="Collector production surfaces are reachable and useful",
            ok=_collector_summary_ok(collector_status),
            detail="Collector dashboard, realtime feed, quotas, pacing, and rollout surfaces should be reachable without paused quotas or failed realtime sources.",
            evidence={
                "collector_dashboard": collector_status.get("collector_dashboard"),
                "summary": collector_summary,
            },
        ),
        _check(
            check_id="collector_hourly_yield_floor",
            title="Collector sources meet the hourly useful-output floor",
            ok=hourly_yield["ok"],
            detail="Browser-managed sources should produce at least five useful items per hour unless rate-limited, blocked, or intentionally exempt.",
            evidence=hourly_yield,
            severity="warning",
        ),
        _check(
            check_id="collector_action_queue_visible",
            title="Collector open actions are visible",
            ok=action_reachable and open_action_count == 0,
            detail="Open Collector actions must be visible in readiness instead of hidden behind green checks.",
            evidence={
                "reachable": action_reachable,
                "count": open_action_count,
                "actions": open_actions[:20],
                "status": action_payload.get("status"),
                "filter": action_payload.get("filter"),
                "error": (collector_actions or {}).get("error") if isinstance(collector_actions, dict) else None,
                "timeout_seconds": (
                    (collector_actions or {}).get("timeout_seconds")
                    if isinstance(collector_actions, dict)
                    else None
                ),
            },
            severity="warning",
        ),
        _check(
            check_id="data_quality_ledger",
            title="Collector evidence has Analyzer and Supabase value paths",
            ok=(data_quality or {}).get("ok") is True,
            detail="Raw Collector signals should resolve into Analyzer timeline, text, media, or compact Supabase indicator evidence.",
            evidence=data_quality or {"status": "unknown", "ok": False, "summary": {}},
            severity="warning",
        ),
        _check(
            check_id="analyst_workflows_available",
            title="Core analyst workflows are mounted",
            ok=analyst_workflows.get("ok") is True,
            detail="Entity review, triage, and case APIs must be mounted before the SPA fallback can return 404.",
            evidence=analyst_workflows,
            severity="warning",
        ),
        _check(
            check_id="analyst_value_path_proven",
            title="Analyst review-to-case export path has live evidence",
            ok=analyst_value_path.get("ok") is True,
            detail="Readiness should prove the analyst can move from review work to durable decisions, cases, and an exportable dossier.",
            evidence=analyst_value_path,
            severity="warning",
        ),
    ]

    critical_failed = [item for item in checks if item["severity"] == "critical" and not item["ok"]]
    return {
        "status": "ok" if not critical_failed else "degraded",
        "ok": not critical_failed,
        "user_stories": USER_STORIES,
        "checks": checks,
        "summary": {
            "total": len(checks),
            "ok": sum(1 for item in checks if item["ok"]),
            "degraded": sum(1 for item in checks if not item["ok"]),
            "critical_failed": len(critical_failed),
        },
    }


async def _production_readiness(request_app: Any | None = None) -> dict[str, Any]:
    try:
        health_timeout = float(os.getenv("ANALYZER_READINESS_HEALTH_TIMEOUT_SECONDS", "20"))
        if health_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        health_timeout = 20.0
    try:
        collector_timeout = float(os.getenv("ANALYZER_READINESS_COLLECTOR_TIMEOUT_SECONDS", "25"))
        if collector_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        collector_timeout = 25.0
    try:
        supabase_timeout = float(os.getenv("ANALYZER_READINESS_SUPABASE_TIMEOUT_SECONDS", "45"))
        if supabase_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        supabase_timeout = 45.0
    try:
        data_quality_timeout = float(os.getenv("ANALYZER_READINESS_DATA_QUALITY_TIMEOUT_SECONDS", "25"))
        if data_quality_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        data_quality_timeout = 25.0
    try:
        action_queue_timeout = float(os.getenv("ANALYZER_READINESS_ACTION_QUEUE_TIMEOUT_SECONDS", "25"))
        if action_queue_timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        action_queue_timeout = 25.0
    started = time.monotonic()

    def _remaining_budget() -> float:
        """Seconds left under the global readiness wall-clock budget."""
        try:
            budget = float(os.getenv("ANALYZER_READINESS_TOTAL_BUDGET_SECONDS", "40"))
            if budget <= 0:
                return float("inf")
        except (TypeError, ValueError):
            budget = 40.0
        return max(0.0, budget - (time.monotonic() - started))

    def _stage_timeout(configured: float) -> float:
        """Cap a configured stage timeout by the remaining global budget.

        Returns 0.0 when fewer than 50ms remain, signalling the caller to skip
        the stage instead of starting work it cannot finish.
        """
        remaining = _remaining_budget()
        if remaining == float("inf"):
            return configured
        if remaining <= 0.05:
            return 0.0
        return min(configured, remaining)

    workflow_probe = partial(_analyst_workflow_status, request_app) if request_app is not None else _analyst_workflow_status
    partial_health: dict[str, Any] = {}

    async def primary_health() -> dict[str, Any]:
        token = _primary_health_snapshot.set(partial_health)
        try:
            return await _health_status()
        finally:
            _primary_health_snapshot.reset(token)

    health_result, collector_result, supabase_result, data_quality_result, action_queue_result, workflow_result, value_path_result = await asyncio.gather(
        with_deadline(primary_health, timeout=_stage_timeout(health_timeout)),
        with_deadline(_collector_status, timeout=_stage_timeout(collector_timeout)),
        with_deadline(_supabase_remote_readback_status, timeout=_stage_timeout(supabase_timeout)),
        with_deadline(_data_quality_ledger_status, timeout=_stage_timeout(data_quality_timeout)),
        with_deadline(_collector_action_queue_status, timeout=_stage_timeout(action_queue_timeout)),
        with_deadline(workflow_probe, timeout=_stage_timeout(health_timeout)),
        with_deadline(_analyst_value_path_status, timeout=_stage_timeout(health_timeout)),
        return_exceptions=True,
    )
    deadline_skips: list[str] = []
    if isinstance(health_result, Exception):
        try:
            timeout_seconds = health_timeout if isinstance(health_result, asyncio.TimeoutError) else 0
            health = None
            retry_budget = _stage_timeout(float(os.getenv("ANALYZER_READINESS_HEALTH_RETRY_TIMEOUT_SECONDS", "90")))
            if retry_budget <= 0.05:
                deadline_skips.append("health_isolated_retry")
            else:
                # Hard external cap: the isolated retry owns an internal 90s-class
                # budget, so enforce the global deadline here too.
                health = await with_deadline(
                    partial(_health_status_retry_after_timeout, health_result, timeout_seconds),
                    timeout=retry_budget,
                )
            if health is None:
                fallback_budget = _stage_timeout(float(os.getenv("ANALYZER_READINESS_HEALTH_FALLBACK_TIMEOUT_SECONDS", "35")))
                if fallback_budget <= 0.05:
                    deadline_skips.append("health_fast_fallback")
                    raise asyncio.TimeoutError("health recovery skipped by global readiness deadline")
                health = await with_deadline(
                    partial(_health_status_fast_fallback,
                        health_result,
                        timeout_seconds,
                    ),
                    timeout=fallback_budget,
                )
            if isinstance(health, dict) and deadline_skips:
                health["deadline_skipped_stages"] = list(deadline_skips)
        except Exception as fallback_exc:  # noqa: BLE001 - readiness should report fallback failure
            health = {
                "analyzer_db": "unknown",
                "collector_db": "unknown",
                "scheduler_freshness": {},
                "supabase_export": {},
                "last_backup_run": {},
                "decision_log": {},
                "face_bridge_audit": {},
                "face_processing": {},
                **(partial_health if isinstance(health_result, asyncio.TimeoutError) else {}),
                "error": f"{health_result.__class__.__name__}: {health_result}",
                "fallback_error": f"{fallback_exc.__class__.__name__}: {fallback_exc}",
                "error_component": "analyzer_health",
                "timeout_seconds": health_timeout if isinstance(health_result, asyncio.TimeoutError) else None,
            }
            if deadline_skips:
                health["deadline_skipped_stages"] = list(deadline_skips)
    else:
        health = health_result
    if isinstance(supabase_result, Exception):
        supabase_remote = {
            "configured": True,
            "reachable": False,
            "error": f"{supabase_result.__class__.__name__}: {supabase_result}",
        }
    else:
        supabase_remote = supabase_result
    supabase_export = dict(health.get("supabase_export") or {})
    supabase_export["remote_readback"] = supabase_remote
    health["supabase_export"] = supabase_export
    if isinstance(collector_result, Exception):
        exc = collector_result
        try:
            retry_budget = _stage_timeout(float(os.getenv("ANALYZER_READINESS_COLLECTOR_RETRY_TIMEOUT_SECONDS", "90")))
            collector_status = None
            if retry_budget <= 0.05:
                deadline_skips.append("collector_isolated_retry")
            else:
                collector_status = await with_deadline(
                    partial(_collector_status_retry_after_timeout, exc, collector_timeout),
                    timeout=retry_budget,
                )
            if collector_status is None:
                try:
                    fallback_timeout = float(os.getenv("ANALYZER_READINESS_COLLECTOR_FALLBACK_TOTAL_TIMEOUT_SECONDS", "45"))
                    if fallback_timeout <= 0:
                        raise ValueError
                except (TypeError, ValueError):
                    fallback_timeout = 45.0
                fallback_budget = _stage_timeout(fallback_timeout)
                if fallback_budget <= 0.05:
                    deadline_skips.append("collector_fallback")
                    raise asyncio.TimeoutError("collector recovery skipped by global readiness deadline")
                collector_status = await with_deadline(_collector_status_fallback, timeout=fallback_budget)
                collector_status["summary"]["primary_error"] = f"{exc.__class__.__name__}: {exc}"
        except Exception as fallback_exc:  # noqa: BLE001 - readiness must report fallback drift
            collector_status = {
                "collector_dashboard": "unreachable",
                "summary": {
                    "error": f"{exc.__class__.__name__}: {exc}",
                    "fallback_error": f"{fallback_exc.__class__.__name__}: {fallback_exc}",
                },
                "surfaces": {},
            }
            if deadline_skips:
                collector_status["summary"]["deadline_skipped_stages"] = list(deadline_skips)
    else:
        collector_status = collector_result
    if isinstance(data_quality_result, Exception):
        cached_data_quality = _cached_data_quality_ledger_status()
        if cached_data_quality is not None:
            data_quality = cached_data_quality
            data_quality["live_probe_error"] = f"{data_quality_result.__class__.__name__}: {data_quality_result}"
            data_quality["live_probe_timeout_seconds"] = (
                data_quality_timeout if isinstance(data_quality_result, asyncio.TimeoutError) else None
            )
        else:
            data_quality = {
                "status": "timeout" if isinstance(data_quality_result, asyncio.TimeoutError) else "error",
                "ok": False,
                "error": f"{data_quality_result.__class__.__name__}: {data_quality_result}",
                "timeout_seconds": data_quality_timeout if isinstance(data_quality_result, asyncio.TimeoutError) else None,
                "summary": {},
            }
    else:
        data_quality = data_quality_result
    if isinstance(action_queue_result, Exception):
        collector_actions = {
            "reachable": False,
            "error": f"{action_queue_result.__class__.__name__}: {action_queue_result}",
            "timeout_seconds": action_queue_timeout if isinstance(action_queue_result, asyncio.TimeoutError) else None,
            "payload": {"status": "error", "count": 0, "actions": []},
        }
    else:
        collector_actions = action_queue_result
    if isinstance(workflow_result, Exception):
        analyst_workflows = {
            "ok": False,
            "missing": ["unknown"],
            "mounted": [],
            "error": f"{workflow_result.__class__.__name__}: {workflow_result}",
        }
    else:
        analyst_workflows = workflow_result
    if isinstance(value_path_result, Exception):
        analyst_value_path = {
            "ok": False,
            "proof": "database",
            "error": f"{value_path_result.__class__.__name__}: {value_path_result}",
            "incomplete_steps": ["unknown"],
            "steps": {},
        }
    else:
        analyst_value_path = value_path_result
    return build_readiness_report(
        health,
        collector_status,
        data_quality,
        collector_actions,
        analyst_workflows,
        analyst_value_path,
    )


@router.get("/production/readiness")
async def production_readiness(request: Request):
    return await _production_readiness(request.app)
