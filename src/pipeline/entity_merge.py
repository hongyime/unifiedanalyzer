"""Reusable entity merge: the dashboard route and the scheduler auto-merge pass
both go through here so a merge is applied exactly one way (links moved,
identity signals moved, source row deleted, merge log + audit written)."""
from __future__ import annotations

from itertools import combinations

from src.pipeline.identity_calibration import record_label
from src.pipeline.entity_scoring import VERIFIED_SIGNAL_TYPES
from src.util.audit_log import append_audit

AUTO_MERGE_MIN_SCORE = 95.0


async def _entity_snapshots(conn, entity_ids: list[str]) -> list[dict]:
    rows = await conn.fetch("""
        SELECT e.id::text AS entity_id,
               e.canonical_name,
               e.tier,
               e.confidence_score,
               e.watch_status,
               l.id::text AS link_id,
               l.source,
               l.platform_id,
               l.platform_username,
               l.platform_name,
               l.link_method,
               l.confidence AS link_confidence
        FROM entities e
        LEFT JOIN entity_platform_links l ON l.entity_id = e.id
        WHERE e.id = ANY($1::uuid[])
        ORDER BY e.id, l.source, l.platform_username NULLS LAST, l.platform_id
    """, entity_ids)
    by_id: dict[str, dict] = {}
    for row in rows:
        eid = row["entity_id"]
        snap = by_id.setdefault(eid, {
            "entity_id": eid,
            "canonical_name": row["canonical_name"],
            "tier": row["tier"],
            "confidence_score": float(row["confidence_score"] or 0),
            "watch_status": row["watch_status"],
            "platform_links": [],
        })
        if row["link_id"]:
            snap["platform_links"].append({
                "link_id": row["link_id"],
                "source": row["source"],
                "platform_id": row["platform_id"],
                "platform_username": row["platform_username"],
                "platform_name": row["platform_name"],
                "link_method": row["link_method"],
                "confidence": float(row["link_confidence"] or 0),
            })
    return list(by_id.values())


async def merge_entity_ids(
    conn,
    source_entity_ids: list[str],
    *,
    actor: str,
    reason: str = "",
    label_reason: str = "dashboard_merge",
) -> dict:
    """Merge entities into the highest-confidence one. Raises LookupError when
    any id is unknown so HTTP callers can map it to 404."""
    entities = await conn.fetch("""
        SELECT id, canonical_name, confidence_score
        FROM entities WHERE id = ANY($1::uuid[])
    """, source_entity_ids)

    if len(entities) != len(source_entity_ids):
        raise LookupError("One or more entities not found")

    primary = max(entities, key=lambda e: e["confidence_score"])
    target_id = primary["id"]
    others = [e["id"] for e in entities if e["id"] != target_id]
    snapshots_before = await _entity_snapshots(conn, source_entity_ids)

    # Capture "same person" labels (1) for every merged pair BEFORE the
    # mutations below move/delete their identity_signals - this is the ground
    # truth that trains the calibrated scorer (no CSV). Snapshots each pair's
    # current feature vector.
    for a, b in combinations(source_entity_ids, 2):
        try:
            await record_label(conn, a, b, 1, label_reason)
        except Exception:
            pass  # labelling must never block a merge

    for oid in others:
        await conn.execute("""
            UPDATE entity_platform_links SET entity_id = $1, updated_at = NOW()
            WHERE entity_id = $2
        """, target_id, oid)

        await conn.execute("""
            UPDATE timeline_events SET entity_id = $1
            WHERE entity_id = $2
        """, target_id, oid)

        await conn.execute("""
            UPDATE alerts SET entity_id = $1
            WHERE entity_id = $2
        """, target_id, oid)

        await conn.execute("""
            UPDATE identity_signals SET entity_id = $1
            WHERE entity_id = $2
        """, target_id, oid)

        await conn.execute("DELETE FROM entities WHERE id = $1", oid)

    link_count = await conn.fetchval(
        "SELECT COUNT(*) FROM entity_platform_links WHERE entity_id = $1", target_id
    )
    await conn.execute("""
        UPDATE entities SET signal_count = $1, updated_at = NOW()
        WHERE id = $2
    """, link_count, target_id)

    await conn.execute("""
        INSERT INTO entity_merge_log (action, source_entity_ids, target_entity_id, reason)
        VALUES ('merge', $1::uuid[], $2, $3)
    """, source_entity_ids, target_id, reason)

    # Hash-chained DB audit + append-only JSONL decision event. Non-fatal.
    await append_audit(
        conn, action="merge_confirmed", actor=actor,
        entity_ids=source_entity_ids,
        payload={
            "target_entity_id": str(target_id),
            "source_entity_ids": [str(x) for x in source_entity_ids],
            "merged_entity_ids": [str(x) for x in others],
            "merged_count": len(others),
            "reason": reason,
            "confidence": 100,
            "entity_snapshots_before": snapshots_before,
        },
    )

    return {"ok": True, "target_entity_id": str(target_id), "merged": len(others)}


def _score_percent(score) -> float | None:
    if score is None:
        return None
    try:
        value = float(score)
    except (TypeError, ValueError):
        return None
    return value * 100 if value <= 1 else value


def _names_compatible(name_a: str, name_b: str) -> bool:
    from src.pipeline.entity_loaders import _name_for_match

    a = set(_name_for_match(name_a or "").lower().split())
    b = set(_name_for_match(name_b or "").lower().split())
    return not a or not b or bool(a & b)


def auto_merge_eligible(
    name_a: str,
    name_b: str,
    signals: list,
    score,
    cross_platform: bool,
) -> bool:
    """Auto-merge only when a VERIFIED identifier links the pair, the score is
    high, and the names do not contradict it (a shared family phone must not
    silently merge two differently-named people)."""
    if not cross_platform:
        return False
    types = {
        (s.get("type") if isinstance(s, dict) else str(s))
        for s in signals or []
    }
    if not types & VERIFIED_SIGNAL_TYPES:
        return False
    pct = _score_percent(score)
    if pct is None or pct < AUTO_MERGE_MIN_SCORE:
        return False
    return _names_compatible(name_a, name_b)
