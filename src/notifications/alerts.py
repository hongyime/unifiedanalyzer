"""Notification dispatchers for all 7 alert types."""

import html
import logging
from datetime import datetime, timezone

from src.notifications import telegram
from src.notifications.intelligence import INTELLIGENCE_ALERT_TYPES, intelligence_run_lines, intelligence_status_lines

logger = logging.getLogger(__name__)

_SEVERITY_ICON = {
    "critical": "⚠️",  # warning sign
    "warning": "\U0001f7e1",     # yellow circle
    "info": "ℹ️",       # info
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _num(value) -> str:
    try:
        return f"{int(value or 0):,}"
    except Exception:
        return "0"


def _esc(value) -> str:
    return html.escape(str(value))


def _ledger(title: str, lines: list[str], *, url: str | None = None, link_label: str = "Open dashboard") -> str:
    """Keep Telegram notifications scannable: title, facts, then one destination."""
    rendered = [f"<b>{title}</b>", *lines]
    if url:
        rendered.append(f"{link_label}: {url}")
    return "\n".join(rendered)


def _signal_label(signal) -> str:
    if not isinstance(signal, dict):
        return str(signal)
    name = str(signal.get("type") or "signal").replace("_", " ")
    conf = signal.get("confidence")
    return f"{name} {float(conf):.0%}" if conf is not None else name


async def notify_startup():
    url = telegram.get_dashboard_url()
    await telegram.send(
        _ledger("● OPS · STARTED", [f"Time: {_now()}", "Next: system is accepting work"], url=url),
        message_type="startup",
    )


async def notify_shutdown():
    await telegram.send(
        _ledger("× OPS · STOPPING", [f"Time: {_now()}", "Next: scheduled work is paused"]),
        message_type="shutdown",
    )


async def notify_new_alerts(alerts: list[dict]):
    if not alerts:
        return
    url = telegram.get_dashboard_url()
    intel = [a for a in alerts if a.get("alert_type") in INTELLIGENCE_ALERT_TYPES]
    lines: list[str] = []
    visible = alerts[:3] if intel else alerts[:4]
    for a in visible:
        icon = _SEVERITY_ICON.get(a.get("severity", "info"), "•")
        severity = str(a.get("severity", "info")).title()
        lines.append(f"{icon} {severity}: {_esc(a.get('title', 'Untitled alert'))}")
    if intel:
        counts: dict[str, int] = {}
        for a in intel:
            counts[a["alert_type"]] = counts.get(a["alert_type"], 0) + 1
        rendered = ", ".join(f"{k.replace('_', ' ').title()}: {v}" for k, v in sorted(counts.items()))
        lines.append(f"Intelligence: {_esc(rendered)}")
    if len(alerts) > len(visible):
        lines.append(f"…and {len(alerts) - len(visible)} more")
    await telegram.send(
        _ledger(f"! ALERTS · {len(alerts)} NEW", lines, url=f"{url}/alerts", link_label="Open alerts"),
        message_type="new_alerts",
    )


async def notify_run_summary(run_type: str, stats: dict, *, run_id: str | None = None):
    events = stats.get("events", 0)
    alerts = stats.get("alerts", 0)
    entities = stats.get("entities", 0)
    signals = stats.get("signals", 0)
    intel_lines = intelligence_run_lines(stats)

    if events == 0 and alerts == 0 and entities == 0 and signals == 0 and not intel_lines:
        return

    icon = "\U0001f504" if run_type == "incremental" else "\U0001f9f9"
    parts = []
    if entities:
        parts.append(f"{entities} entities")
    if events:
        parts.append(f"{events} events")
    if alerts:
        parts.append(f"{alerts} alerts")
    if signals:
        parts.append(f"{signals} signals")

    lines: list[str] = []
    if parts:
        lines.append(f"Activity: {' · '.join(parts)}")
    lines.extend(intel_lines)
    await telegram.send(
        _ledger(
            f"{icon} RUN · {run_type.title()} complete",
            lines[:3],
            url=f"{telegram.get_dashboard_url()}/runs",
            link_label="Open runs",
        ),
        message_type="run_summary",
        related_run_id=run_id,
    )


async def notify_collector_health(issues: list[dict]):
    if not issues:
        return
    url = telegram.get_collector_dashboard_url()
    lines = [f"• <b>{_esc(issue['source'])}</b>: {_esc(issue['message'])}" for issue in issues[:4]]
    if len(issues) > 4:
        lines.append(f"…and {len(issues) - 4} more")
    await telegram.send(
        _ledger("! COLLECTOR · ATTENTION", lines, url=f"{url}/collectors", link_label="Open collectors"),
        message_type="collector_health",
    )


async def notify_daily_digest(digest: dict):
    url = telegram.get_dashboard_url()
    lines = [
        f"People: {digest['entity_count']} ({digest['primary']} primary · {digest['secondary']} secondary)",
        f"Faces: {digest.get('faces_linked', 0)} linked",
        f"Alerts (24 h): {digest['alerts_24h']} new · {digest['unread']} unread",
        f"Activity: {digest['events_24h']} events · {digest['runs_24h']} runs",
    ]
    attention = [
        *[f"phases: {', '.join(digest['failing_phases'])}" for _ in [0] if digest.get("failing_phases")],
        *[f"collectors: {', '.join(digest['collectors_down'])}" for _ in [0] if digest.get("collectors_down")],
    ]
    if attention:
        lines.append(f"Attention: {'; '.join(attention)}")
    elif digest.get("most_active"):
        lines.append(f"Focus: {_esc(digest['most_active'])}")
    await telegram.send(_ledger("▣ DAILY DIGEST", lines, url=url), message_type="daily_digest")


async def notify_merge_candidate(entity_a_name: str, entity_b_name: str,
    confidence: float,
    shared_signal: str,
    *,
    candidate: dict | None = None,
) -> bool:
    """Send a merge-review notification.

    If *candidate* is supplied (full dict from entity_relationships + platform
    links + face look-up) the message includes handles, score, deciding signals,
    face-crop links, and a 2-button inline keyboard so the reviewer can act
    directly from Telegram.
    If *candidate* is None (legacy call) the plain-text fallback is sent.
    """
    from src.notifications.merge_bot import callback_data_yes, callback_data_no

    base_url = telegram.get_dashboard_url()

    if candidate:
        id_a = candidate.get("entity_a", "")
        id_b = candidate.get("entity_b", "")
        name_a = _esc(candidate.get("name_a") or entity_a_name or "Unknown")
        name_b = _esc(candidate.get("name_b") or entity_b_name or "Unknown")
        score = candidate.get("score")
        score_str = f"{float(score):.0%}" if score is not None else f"{confidence:.0%}"
        cross = "cross-platform" if candidate.get("cross_platform") else "same platform"
        signals: list = candidate.get("signals") or [shared_signal]
        sig_str = " · ".join(_signal_label(s) for s in signals[:6]) or shared_signal
        handles_a: list = candidate.get("handles_a") or []
        handles_b: list = candidate.get("handles_b") or []
        ha_str = " · ".join(_esc(h) for h in handles_a[:5]) if handles_a else ""
        hb_str = " · ".join(_esc(h) for h in handles_b[:5]) if handles_b else ""
        face_a_rel = candidate.get("face_a")
        face_b_rel = candidate.get("face_b")

        lines = [
            f"A: <b>{name_a}</b>",
            f"B: <b>{name_b}</b>",
            f"Score: {score_str} · {cross}",
        ]
        if ha_str:
            lines.append(f"A handles: {ha_str}")
        if hb_str:
            lines.append(f"B handles: {hb_str}")
        if sig_str:
            lines.append(f"Evidence: {_esc(sig_str)}")
        if face_a_rel:
            lines.append(f"Face A: {base_url}{face_a_rel}")
        if face_b_rel:
            lines.append(f"Face B: {base_url}{face_b_rel}")

        text = _ledger("↔ REVIEW · PROBABLE MATCH", lines[:6], url=f"{base_url}/review", link_label="Open review queue")

        # Only attach the keyboard when we have both entity IDs
        reply_markup: dict | None = None
        if id_a and id_b:
            reply_markup = {
                "inline_keyboard": [[
                    {"text": "\u2705 Merge records", "callback_data": callback_data_yes(id_a, id_b)},
                    {"text": "\u274c Keep separate", "callback_data": callback_data_no(id_a, id_b)},
                ]]
            }

        return await telegram.send(text, reply_markup=reply_markup, message_type="merge_candidate")

    # Fallback: legacy plain-text send (no candidate data, no buttons)
    return await telegram.send(
        _ledger(
            "↔ REVIEW · PROBABLE MATCH",
            [
                f"A: <b>{_esc(entity_a_name)}</b>",
                f"B: <b>{_esc(entity_b_name)}</b>",
                f"Score: {confidence:.0%}",
                f"Evidence: {_esc(shared_signal)}",
            ],
            url=f"{base_url}/entities",
            link_label="Open people",
        ),
        message_type="merge_candidate",
    )

async def notify_error(run_type: str, error: str):
    await telegram.send(
        _ledger(
            "× PIPELINE · FAILED",
            [f"Run: {_esc(run_type.title())}", f"Reason: <code>{_esc(error[:500])}</code>"],
            url=f"{telegram.get_dashboard_url()}/runs",
            link_label="Open runs",
        ),
        message_type="error",
    )


async def notify_status(s: dict):
    """Concise status heartbeat: one fact per line, counts first."""
    url = telegram.get_dashboard_url()
    unrecovered_failures = int(s.get("failed_runs_24h", 0) or 0)
    recovered_failures = int(s.get("recovered_failed_runs_24h", 0) or 0)

    healthy = bool(s.get("db_ok")) and not unrecovered_failures and not s.get("failing_phases")
    run_state = str(s.get("run_state") or "unknown").replace(" · ", " ")
    attention = []
    if s.get("failing_phases"):
        attention.append(f"phases: {', '.join(s['failing_phases'])}")
    if s.get("collectors_down"):
        attention.append(f"collectors: {', '.join(s['collectors_down'])}")
    if not attention:
        attention.append("none")
    intel_lines = intelligence_status_lines(s.get("intelligence"))
    lines = [
        f"Pipeline: {run_state}",
        f"People: {_num(s.get('entity_count'))} · Faces: {_num(s.get('faces_linked'))} linked",
        f"Alerts: {_num(s.get('alerts_24h'))} new · {_num(s.get('unread'))} unread",
        f"Runs: {unrecovered_failures} unrecovered · {recovered_failures} recovered",
        f"Attention: {'; '.join(attention)}",
    ]
    if intel_lines:
        lines.append(f"Intel: {intel_lines[0]}")
    await telegram.send(
        _ledger(f"{'●' if healthy else '!'} OPS · {'HEALTHY' if healthy else 'ATTENTION'} · {_now()}", lines[:6], url=url),
        message_type="status",
    )


# ---------------------------------------------------------------------------
# Identity digest — concise 24-h command-center card
# ---------------------------------------------------------------------------


async def build_identity_digest() -> dict:
    """Query the last-24 h identity-activity summary for the command-center digest.

    Imported by both scheduler (scheduled tick) and merge_bot (/digest command).
    DB imports are lazy so this module stays importable without a live pool.
    """
    from src.db.connection import get_analyzer_pool, get_collector_pool
    from src.merge_candidates import merge_candidate_min_weight

    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        new_entities = await conn.fetchval(
            "SELECT COUNT(*) FROM entities WHERE created_at > NOW() - INTERVAL '24 hours'"
        )
        new_signals = await conn.fetchval(
            "SELECT COUNT(*) FROM identity_signals WHERE created_at > NOW() - INTERVAL '24 hours'"
        )
        min_w = merge_candidate_min_weight()
        merge_backlog = await conn.fetchval(
            """
            SELECT COUNT(*) FROM entity_relationships
            WHERE relationship_type = 'same_person_probability'
              AND COALESCE(
                    CASE WHEN jsonb_typeof(sources->'score') = 'number'
                         THEN (sources->>'score')::float8 * 100
                    END,
                    weight
                  ) >= $1
            """,
            min_w,
        )

    # Collector DB: new maigret-discovered accounts in 24 h (best-effort)
    new_discovered = 0
    try:
        cpool = get_collector_pool()
        async with cpool.acquire() as cconn:
            new_discovered = int(await cconn.fetchval(
                """
                SELECT COUNT(*) FROM recon_observations
                WHERE module = 'maigret'
                  AND observation_type = 'ACCOUNT_EXTERNAL_OWNED'
                  AND created_at > NOW() - INTERVAL '24 hours'
                """
            ) or 0)
    except Exception:
        pass

    return {
        "new_entities": int(new_entities or 0),
        "new_signals": int(new_signals or 0),
        "new_discovered": int(new_discovered or 0),
        "merge_backlog": int(merge_backlog or 0),
    }


async def notify_identity_digest(d: dict, *, thread_id: int | None = None) -> bool:
    """Push a concise 24-h identity-activity card to Telegram.

    Returns True when the send succeeded.  Called by the scheduler tick
    and by /digest on-demand.
    """
    url = telegram.get_dashboard_url()
    return await telegram.send(
        _ledger(
            "▣ IDENTITY DIGEST · LAST 24 H",
            [
                f"People: {d['new_entities']} new",
                f"Signals: {d['new_signals']} new",
                f"Recon: {d['new_discovered']} discovered accounts",
                f"Review queue: {d['merge_backlog']} candidates",
            ],
            url=f"{url}/entities",
            link_label="Open people",
        ),
        message_type="identity_digest",
        thread_id=thread_id,
    )
