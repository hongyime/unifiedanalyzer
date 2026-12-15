"""Readiness analyst-workflow checks split from readiness.py (T05)."""
from __future__ import annotations

import os
import logging
from typing import Any

from fastapi.routing import iter_route_contexts


logger = logging.getLogger(__name__)

async def _analyst_workflow_status(api_app: Any | None = None) -> dict[str, Any]:
    required = {
        "/api/entities": "entities",
        "/api/review/candidates": "review_candidates",
        "/api/triage": "triage",
        "/api/cases": "cases",
    }
    try:
        if api_app is None:
            from src.api import app as api_app_module

            api_app = api_app_module.app

        # Included routers retain their prefixes in FastAPI's route tree.
        # Inspect effective routes through the public traversal API.
        mounted = {
            context.path
            for context in iter_route_contexts(api_app.routes)
            if context.path
        }
    except Exception as exc:  # noqa: BLE001 - readiness should report route proof drift
        return {
            "ok": False,
            "required": required,
            "mounted": [],
            "missing": list(required),
            "error": f"{exc.__class__.__name__}: {exc}",
        }
    missing = [path for path in required if path not in mounted]
    if missing:
        http_probe = await _analyst_workflow_http_probe(required)
        if http_probe.get("ok") is True:
            return http_probe
    return {
        "ok": not missing,
        "required": required,
        "mounted": sorted(path for path in mounted if path in required),
        "missing": missing,
    }


async def _analyst_workflow_http_probe(required: dict[str, str]) -> dict[str, Any]:
    try:
        import httpx
    except Exception as exc:  # noqa: BLE001 - readiness should report missing probe deps
        return {
            "ok": False,
            "required": required,
            "mounted": [],
            "missing": list(required),
            "probe": "http",
            "error": f"{exc.__class__.__name__}: {exc}",
        }
    base_url = os.getenv("ANALYZER_READINESS_SELF_BASE_URL", "http://127.0.0.1:8002").rstrip("/")
    probe_paths = {
        "/api/entities": "/api/entities?limit=1",
        "/api/review/candidates": "/api/review/candidates?limit=1",
        "/api/triage": "/api/triage",
        "/api/cases": "/api/cases",
    }
    try:
        timeout = float(os.getenv("ANALYZER_READINESS_WORKFLOW_TIMEOUT_SECONDS", "8"))
        if timeout <= 0:
            raise ValueError
    except (TypeError, ValueError):
        timeout = 8.0
    results: dict[str, Any] = {}
    missing: list[str] = []
    async with httpx.AsyncClient(timeout=timeout) as client:
        for path, probe_path in probe_paths.items():
            try:
                resp = await client.get(f"{base_url}{probe_path}")
                results[path] = {
                    "status_code": resp.status_code,
                    "content_type": resp.headers.get("content-type"),
                }
                if resp.status_code >= 400:
                    missing.append(path)
            except Exception as exc:  # noqa: BLE001 - readiness evidence should carry probe failure
                results[path] = {"error": f"{exc.__class__.__name__}: {exc}"}
                missing.append(path)
    return {
        "ok": not missing,
        "required": required,
        "mounted": [path for path in required if path not in missing],
        "missing": missing,
        "probe": "http",
        "results": results,
    }


async def _analyst_value_path_status() -> dict[str, Any]:
    """Read-only proof that analyst routes have usable evidence behind them."""
    from src.db.connection import get_analyzer_pool
    from src.merge_candidates import merge_candidate_min_weight

    decision_actions = [
        "merge_entities",
        "dismiss_match",
        "merge_confirmed",
        "dismiss_identity_candidate",
        "confirm_relationship",
        "reject_relationship",
        "confirm_location",
        "reject_location",
        "assign_media_owner",
        "reject_media_owner",
        "assign_person_in_photo",
        "reject_person_in_photo",
        "assign_target_tier",
        "add_note",
        "adjust_source_confidence",
    ]
    min_weight = merge_candidate_min_weight()
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        tables = await conn.fetchrow(
            """
            SELECT
              to_regclass('public.entity_relationships') IS NOT NULL AS entity_relationships,
              to_regclass('public.audit_log') IS NOT NULL AS audit_log,
              to_regclass('public.cases') IS NOT NULL AS cases,
              to_regclass('public.case_items') IS NOT NULL AS case_items
            """
        )
        missing_tables = [
            name
            for name in ("entity_relationships", "audit_log", "cases", "case_items")
            if not bool(tables[name])
        ]
        if missing_tables:
            return {
                "ok": False,
                "missing_tables": missing_tables,
                "proof": "database",
                "steps": {
                    "review_candidate": {"ok": False, "count": 0},
                    "durable_decision": {"ok": False, "count": 0},
                    "case_item": {"ok": False, "count": 0},
                    "case_export": {"ok": False, "path": None},
                },
            }

        review_candidate_count = int(await conn.fetchval(
            """
            SELECT count(*)::bigint
            FROM entity_relationships r
            WHERE r.relationship_type = 'same_person_probability'
              AND COALESCE(
                    CASE WHEN jsonb_typeof(r.sources->'score') = 'number'
                         THEN (r.sources->>'score')::float8 * 100
                    END,
                    r.weight
                  ) >= $1
            """,
            min_weight,
        ) or 0)
        durable_decision_count = int(await conn.fetchval(
            """
            SELECT count(*)::bigint
            FROM audit_log
            WHERE action = ANY($1::text[])
              AND decision_jsonl_written_at IS NOT NULL
              AND decision_jsonl_error IS NULL
            """,
            decision_actions,
        ) or 0)
        case_item_count = int(await conn.fetchval("SELECT count(*)::bigint FROM case_items") or 0)
        sample_case = await conn.fetchrow(
            """
            SELECT c.id::text AS id, c.name, count(ci.id)::bigint AS item_count
            FROM cases c
            JOIN case_items ci ON ci.case_id = c.id
            GROUP BY c.id, c.name
            ORDER BY max(ci.created_at) DESC NULLS LAST, c.updated_at DESC NULLS LAST
            LIMIT 1
            """
        )

    case_export_path = f"/api/cases/{sample_case['id']}/export" if sample_case else None
    steps = {
        "review_candidate": {
            "ok": review_candidate_count > 0,
            "count": review_candidate_count,
            "route": "/api/review/candidates",
            "min_weight": min_weight,
        },
        "durable_decision": {
            "ok": durable_decision_count > 0,
            "count": durable_decision_count,
            "source": "audit_log",
            "requires_jsonl": True,
        },
        "case_item": {
            "ok": case_item_count > 0,
            "count": case_item_count,
            "route": "/api/cases/{case_id}/items",
            "sample_case_id": sample_case["id"] if sample_case else None,
            "sample_case_name": sample_case["name"] if sample_case else None,
            "sample_case_item_count": int(sample_case["item_count"]) if sample_case else 0,
        },
        "case_export": {
            "ok": sample_case is not None,
            "path": case_export_path,
            "formats": ["json", "csv"],
        },
    }
    incomplete = [name for name, step in steps.items() if not step["ok"]]
    return {
        "ok": not incomplete,
        "proof": "database",
        "missing_tables": [],
        "incomplete_steps": incomplete,
        "steps": steps,
    }


