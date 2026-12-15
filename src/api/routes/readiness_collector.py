"""Readiness collector checks split from readiness.py (T05)."""
from __future__ import annotations

import os
import logging
from typing import Any


from src.api.routes.readiness_probes import USER_STORIES

logger = logging.getLogger(__name__)

def _ok(value: Any) -> bool:
    return value is True or value == "ok" or value == "connected"


def _check(
    *,
    check_id: str,
    title: str,
    ok: bool,
    detail: str,
    evidence: dict[str, Any],
    severity: str = "critical",
) -> dict[str, Any]:
    user_story = USER_STORIES.get(check_id, {})
    return {
        "id": check_id,
        "title": title,
        "ok": bool(ok),
        "status": "ok" if ok else "degraded",
        "severity": severity,
        "user_story": user_story,
        "detail": detail,
        "evidence": evidence,
    }


def _collector_summary_ok(collector_status: dict[str, Any]) -> bool:
    if collector_status.get("collector_dashboard") != "ok":
        return False
    summary = collector_status.get("summary") or {}
    source_issue_samples = [
        item for item in (summary.get("source_issue_samples") or [])
        if isinstance(item, dict)
    ]

    def _soft_issue(item: dict[str, Any]) -> bool:
        if item.get("rollup_exclude") is True:
            return True
        if str(item.get("source") or "") in {"browser_extension", "source_liveness"}:
            return True
        if str(item.get("status_severity") or "").lower() in {"ok", "info", "quiet", "warning"}:
            return True
        blocker = item.get("blocker") if isinstance(item.get("blocker"), dict) else {}
        if str(blocker.get("severity") or "").lower() in {"ok", "info", "quiet", "warning"}:
            return True
        return False

    if source_issue_samples:
        hard_source_issues = sum(1 for item in source_issue_samples if not _soft_issue(item))
    else:
        hard_source_issues = int(summary.get("hard_source_issues", summary.get("source_issues") or 0) or 0)
    browser_issue_samples = [
        item for item in (summary.get("browser_extension_issue_samples") or [])
        if isinstance(item, dict)
    ]
    if browser_issue_samples:
        browser_extension_issues = sum(
            1 for item in browser_issue_samples
            if str(item.get("severity") or "error").lower() not in {"ok", "info", "quiet", "warning"}
        )
    else:
        browser_extension_issues = int(summary.get("browser_extension_issues") or 0)
    warning_only_degraded = (
        hard_source_issues == 0
        and browser_extension_issues == 0
        and (
            int(summary.get("source_issues") or 0) > 0
            or int(summary.get("browser_extension_issues") or 0) > 0
        )
    )
    diagnostic_only_source_issue = (
        hard_source_issues == 0
        and browser_extension_issues == 0
        and int(summary.get("source_issues") or 0) > 0
        and source_issue_samples
        and all(
            str((item or {}).get("source") or "") == "browser_extension"
            and "diagnostics unavailable" in str((item or {}).get("message") or "").lower()
            for item in source_issue_samples
        )
    )
    browser_yield_live = set()
    for row in (summary.get("media_yield_current_hour") or []):
        if not isinstance(row, dict) or int(row.get("stored_rolling_60m") or 0) <= 0:
            continue
        status = str(row.get("status") or "live").lower()
        blocker = row.get("blocker") if isinstance(row.get("blocker"), dict) else {}
        blocker_kind = str(blocker.get("kind") or "").lower()
        blocker_severity = str(blocker.get("severity") or "").lower()
        if status == "live" or (
            status == "unknown"
            and blocker_kind in {"stats_unavailable", "none", ""}
            and blocker_severity in {"ok", "info", "warning", ""}
        ):
            browser_yield_live.add(str(row.get("source") or "").lower())
    diagnostic_timeout_but_collecting = diagnostic_only_source_issue and {
        "facebook",
        "instagram",
        "threads",
        "x",
    }.issubset(browser_yield_live)
    fallback_yield_collecting = (
        bool(summary.get("primary_error"))
        and hard_source_issues == 0
        and browser_extension_issues == 0
        and bool(browser_yield_live)
    )
    if (
        summary.get("dashboard_health_effective_status", summary.get("dashboard_health_status")) != "ok"
        and not diagnostic_timeout_but_collecting
        and not fallback_yield_collecting
        and not warning_only_degraded
    ):
        return False
    if hard_source_issues > 0:
        return False
    if browser_extension_issues > 0:
        return False
    browser_ingest_state = summary.get("browser_ingest_effective_state", summary.get("browser_ingest_state"))
    if diagnostic_timeout_but_collecting and browser_ingest_state == "unknown":
        browser_ingest_state = "active"
    if browser_ingest_state in {None, "", "unknown"} and browser_yield_live:
        browser_ingest_state = "active"
    if browser_ingest_state not in {
        "active",
        "active_via_maintenance",
    }:
        return False
    maintenance_state = str(summary.get("browser_maintenance_state") or "")
    # A past terminal-degraded pass whose detail says the loop is merely
    # sleeping after a nonzero exit must not fail critical readiness when
    # every current signal (dashboard, ingest, hard issues, vault) is green.
    maintenance_sleeping_after_nonzero = (
        maintenance_state == "degraded"
        and "sleeping after nonzero pass" in str(summary.get("browser_maintenance_detail") or "").lower()
        and int(summary.get("hard_source_issues") or 0) == 0
        and int(summary.get("browser_extension_issues") or 0) == 0
        and str(summary.get("dashboard_health_effective_status", summary.get("dashboard_health_status"))) == "ok"
    )
    maintenance_ok = (
        summary.get("browser_maintenance_state") == "ok"
        or (
            summary.get("browser_maintenance_state") == "running"
            and summary.get("browser_maintenance_last_terminal_state") == "ok"
        )
        or (
            fallback_yield_collecting
        )
        or maintenance_sleeping_after_nonzero
    )
    dashboard_current_ok = (
        summary.get("dashboard_health_effective_status", summary.get("dashboard_health_status")) == "ok"
        or diagnostic_timeout_but_collecting
        or fallback_yield_collecting
        or warning_only_degraded
    )
    browser_current_ok = (
        dashboard_current_ok
        and (int(summary.get("source_issues") or 0) == 0 or diagnostic_timeout_but_collecting or warning_only_degraded)
        and hard_source_issues == 0
        and browser_extension_issues == 0
        and browser_ingest_state in {"active", "active_via_maintenance"}
        and (
            str(summary.get("browser_maintenance_detail") or "") == "browser extension tabs unhealthy after reload/profile restart"
            or warning_only_degraded
            or (
                maintenance_state == "running"
                and not bool(summary.get("browser_maintenance_stale"))
                and not bool(summary.get("browser_maintenance_running_stalled"))
                and not bool(summary.get("browser_maintenance_running_without_active_pass"))
            )
        )
    )
    if not maintenance_ok and not browser_current_ok:
        return False
    if (
        summary.get("cookie_vault_ok") is not True
        and summary.get("cookie_vault_effective_latest_restorable") is not True
    ):
        return False
    if summary.get("cookie_vault_missing_auth_platforms"):
        return False
    failed_sources = summary.get("realtime_failed_sources") or []
    hard_failed = [
        item for item in failed_sources
        if int((item or {}).get("failed") or 0) > 0
    ]
    return not hard_failed


def _collector_hourly_yield_report(summary: dict[str, Any]) -> dict[str, Any]:
    try:
        threshold = max(1, int(os.getenv("COLLECTOR_READINESS_MIN_USEFUL_ITEMS_PER_HOUR", "5")))
    except (TypeError, ValueError):
        threshold = 5
    rows = [
        row for row in (summary.get("media_yield_current_hour") or [])
        if isinstance(row, dict)
    ]
    by_source = {
        str(row.get("source") or ""): row
        for row in rows
        if row.get("source")
    }
    configured = os.getenv("COLLECTOR_READINESS_HOURLY_YIELD_SOURCES")
    if configured:
        monitored_sources = sorted({
            item.strip().lower()
            for item in configured.split(",")
            if item.strip()
        })
    else:
        monitored_sources = sorted({
            str(source).lower()
            for source in (summary.get("browser_ingest_active_platforms") or [])
            if str(source).lower() not in {"bridge", "strava"}
        })
    paused_services = {
        str(row.get("service") or "").lower()
        for row in (summary.get("quota_paused_samples") or [])
        if isinstance(row, dict)
    }
    failing = []
    exempt = []
    passing = []
    for source in monitored_sources:
        row = by_source.get(source)
        if row is None:
            failing.append({
                "source": source,
                "reason": "missing source-matrix row",
                "useful_rolling_60m": 0,
            })
            continue
        rolling_value = row.get("stored_rolling_60m")
        if rolling_value is not None:
            useful = int(rolling_value or 0)
            useful_field = "stored_rolling_60m"
            collection_mode = str(row.get("collection_mode") or "").lower()
            if useful < threshold and ("headless" in collection_mode or "backend" in collection_mode):
                backend_useful = max(
                    int(row.get("media_current_hour") or 0),
                    int(row.get("records_current_hour") or 0),
                    int(row.get("messages_current_hour") or 0),
                )
                if backend_useful > useful:
                    useful = backend_useful
                    useful_field = "current_hour_backend_fallback"
        else:
            useful = max(
                int(row.get("media_current_hour") or 0),
                int(row.get("records_current_hour") or 0),
                int(row.get("messages_current_hour") or 0),
            )
            useful_field = "current_hour_fallback"
        reason = ""
        blocker = row.get("blocker") if isinstance(row.get("blocker"), dict) else {}
        blocker_kind = str(blocker.get("kind") or "").lower()
        blocker_severity = str(blocker.get("severity") or "").lower()
        rate_limit = row.get("rate_limit") if isinstance(row.get("rate_limit"), dict) else {}
        stats_unavailable = blocker_kind == "stats_unavailable"
        current_pressure = (
            int(row.get("rate_limits_current_hour") or 0) > 0
            or int(row.get("access_errors_current_hour") or 0) > 0
            or rate_limit.get("active_now") is True
        )
        nonblocking_exemption = blocker_kind in {"", "none", "stats_unavailable"} and blocker_severity in {"", "ok", "warning"}
        if current_pressure:
            reason = "source is under current rate-limit or access pressure"
        elif row.get("exempt") and not nonblocking_exemption:
            reason = "source is down, blocked, messaging-only, rate-limited, or auth-limited"
        elif source in paused_services:
            reason = "quota paused"
        if reason:
            item = dict(row)
            item["useful_rolling_60m"] = useful
            item["useful_basis"] = useful_field
            item["reason"] = reason
            exempt.append(item)
            continue
        if stats_unavailable and useful < threshold:
            item = dict(row)
            item["useful_rolling_60m"] = useful
            item["useful_basis"] = useful_field
            item["reason"] = "source-matrix stats unavailable and useful output below floor"
            failing.append(item)
            continue
        if useful >= threshold:
            item = dict(row)
            item["useful_rolling_60m"] = useful
            item["useful_basis"] = useful_field
            passing.append(item)
        else:
            item = dict(row)
            item["useful_rolling_60m"] = useful
            item["useful_basis"] = useful_field
            item["reason"] = f"below {threshold}/rolling-hour useful-output floor"
            failing.append(item)
    return {
        "ok": not failing,
        "threshold": threshold,
        "monitored_sources": monitored_sources,
        "passing": passing,
        "failing": failing,
        "exempt": exempt,
    }


def _supabase_populated_ok(supabase: dict[str, Any], supabase_remote: dict[str, Any]) -> bool:
    """Return True when Supabase export is drained and remote covers retained rows."""
    supabase_exported_count = int(supabase.get("exported_count") or 0)
    supabase_remote_count = int(supabase_remote.get("row_count") or 0)
    if not (
        supabase.get("ok") is True
        and supabase.get("ready_to_export") == 0
        and supabase_exported_count > 0
        and supabase.get("raw_mirror") is False
        and supabase_remote.get("reachable") is True
        and supabase_remote.get("table_exists") is True
    ):
        return False
    raw_recent = supabase.get("exported_recent_count")
    if raw_recent is None:
        return supabase_remote_count >= supabase_exported_count
    return supabase_remote_count >= int(raw_recent or 0)
