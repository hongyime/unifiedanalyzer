"""Deterministic entity convergence for exact cross-platform handles.

Two layers:
1. IG<->Threads exact handle is Meta-guaranteed same-person (no guards).
2. Any-platform exact username match (normalized, length >= 3 chars,
   handle on <= 10 entities = resolver COMMON_USERNAME_ACCOUNTS bound):
   all entities sharing that exact handle converge to one survivor.

When accounts were persisted as *different* entities in earlier runs, the
resolver's link upsert cannot move them (ON CONFLICT never updates
entity_id under the no-auto-merge policy). This module converges them:
re-point one entity's links/artifacts to the survivor, retarget signals,
delete emptied entities, and log to entity_merge_log. Idempotent.
"""
from __future__ import annotations

import logging

from src.db.connection import get_analyzer_pool

logger = logging.getLogger(__name__)


_MAX_ENTITIES_PER_HANDLE = 10
_MIN_HANDLE_LEN = 3
_ARTIFACT_TABLES = (
    "timeline_events",
    "alerts",
    "identity_signals",
    "entity_faces",
    "location_evidence",
)


def _norm_handle(value: object) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def plan_exact_handle_groups(links: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for link in links:
        if link.get("retracted_at") is not None:
            continue
        handle = _norm_handle(link.get("platform_username"))
        if len(handle) < _MIN_HANDLE_LEN:
            continue
        group = groups.setdefault(handle, {"entities": set(), "links": []})
        group["entities"].add(str(link["entity_id"]))
        group["links"].append(link)
    planned = []
    for handle, group in sorted(groups.items()):
        if len(group["entities"]) <= 1 or len(group["entities"]) > _MAX_ENTITIES_PER_HANDLE:
            continue
        sources = {str(l.get("source") or "") for l in group["links"]}
        if len(sources) < 2:
            continue
        if sources <= {"instagram", "threads"}:
            continue
        planned.append({
            "handle": handle,
            "entity_ids": sorted(group["entities"]),
            "links": group["links"],
        })
    return planned


async def _merge_entity_into(conn, survivor, loser) -> int:
    moved = await conn.fetchval(
        "SELECT count(*) FROM entity_platform_links WHERE entity_id = $1", loser
    )
    await conn.execute(
        "UPDATE entity_platform_links SET entity_id = $1, updated_at = NOW() WHERE entity_id = $2",
        survivor, loser,
    )
    for table in _ARTIFACT_TABLES:
        await conn.execute(f"UPDATE {table} SET entity_id = $1 WHERE entity_id = $2", survivor, loser)
    await conn.execute(
        "DELETE FROM behavioral_profiles WHERE entity_id = $1 AND EXISTS (SELECT 1 FROM entities WHERE id = $2)",
        loser, survivor,
    )
    await conn.execute(
        "UPDATE behavioral_profiles SET entity_id = $1 WHERE entity_id = $2", survivor, loser
    )
    await conn.execute(
        """
        UPDATE entity_relationships SET entity_a_id = $1 WHERE entity_a_id = $2
          AND NOT EXISTS (
              SELECT 1 FROM entity_relationships r2
              WHERE r2.entity_a_id = $1 AND r2.entity_b_id = entity_relationships.entity_b_id
                AND r2.relationship_type = entity_relationships.relationship_type
          )
        """,
        survivor, loser,
    )
    await conn.execute(
        """
        UPDATE entity_relationships SET entity_b_id = $1 WHERE entity_b_id = $2
          AND NOT EXISTS (
              SELECT 1 FROM entity_relationships r2
              WHERE r2.entity_a_id = entity_relationships.entity_a_id AND r2.entity_b_id = $1
                AND r2.relationship_type = entity_relationships.relationship_type
          )
        """,
        survivor, loser,
    )
    await conn.execute(
        "DELETE FROM entity_relationships WHERE entity_a_id = $1 OR entity_b_id = $1", loser
    )
    await conn.execute("DELETE FROM entities WHERE id = $1", loser)
    return int(moved or 0)


async def converge_deterministic_pairs(limit: int = 500) -> dict:
    pool = get_analyzer_pool()
    stats = {
        "pairs_scanned": 0,
        "pairs_converged": 0,
        "links_moved": 0,
        "handles_scanned": 0,
        "handles_converged": 0,
        "entities_merged": 0,
    }
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT a.entity_id AS ig_entity, a.platform_id AS ig_pid,
                   b.entity_id AS th_entity, b.platform_id AS th_pid
            FROM entity_platform_links a
            JOIN entity_platform_links b
              ON b.source = 'threads'
             AND lower(b.platform_username) = lower(a.platform_username)
            WHERE a.source = 'instagram'
              AND a.retracted_at IS NULL AND b.retracted_at IS NULL
              AND a.platform_username IS NOT NULL AND a.platform_username <> ''
              AND a.entity_id <> b.entity_id
            ORDER BY a.platform_username
            LIMIT $1
            """,
            max(1, int(limit)),
        )
        stats["pairs_scanned"] = len(rows)
        async with conn.transaction():
            for row in rows:
                ig_entity = row["ig_entity"]
                th_entity = row["th_entity"]
                survivor = await conn.fetchval(
                    """
                    SELECT id FROM entities
                    WHERE id IN ($1, $2)
                    ORDER BY confidence_score DESC NULLS LAST, signal_count DESC NULLS LAST, id
                    LIMIT 1
                    """,
                    ig_entity, th_entity,
                )
                if survivor is None:
                    continue
                loser = th_entity if str(survivor) == str(ig_entity) else ig_entity
                stats["links_moved"] += await _merge_entity_into(conn, survivor, loser)
                await conn.execute(
                    """
                    INSERT INTO identity_signals
                        (entity_id, signal_type, source_platform, source_table, source_column,
                         source_record_id, target_platform, target_record_id, value, confidence)
                    VALUES ($1::uuid, 'instagram_threads_linked', 'instagram', 'entity_platform_links',
                            'platform_username', $2, 'threads', $3, $4, 0.99)
                    ON CONFLICT DO NOTHING
                    """,
                    survivor, str(row["ig_pid"]), str(row["th_pid"]), str(row["ig_pid"]),
                )
                await conn.execute(
                    """
                    INSERT INTO entity_merge_log (action, source_entity_ids, target_entity_id, reason)
                    VALUES ('merge', $1::uuid[], $2, 'deterministic_instagram_threads_linked')
                    """,
                    [ig_entity, th_entity], survivor,
                )
                stats["pairs_converged"] += 1

        all_links = [dict(r) for r in await conn.fetch(
            """
            SELECT id::text AS id, entity_id::text AS entity_id, source, platform_id,
                   platform_username, retracted_at
            FROM entity_platform_links
            WHERE retracted_at IS NULL AND platform_username IS NOT NULL AND platform_username <> ''
            """
        )]
        planned = plan_exact_handle_groups(all_links)[: max(1, int(limit))]
        stats["handles_scanned"] = len(planned)
        async with conn.transaction():
            for group in planned:
                entity_ids = group["entity_ids"]
                survivor = await conn.fetchval(
                    """
                    SELECT id FROM entities
                    WHERE id = ANY($1::uuid[])
                    ORDER BY confidence_score DESC NULLS LAST, signal_count DESC NULLS LAST, id
                    LIMIT 1
                    """,
                    entity_ids,
                )
                if survivor is None:
                    continue
                merged = 0
                for loser in entity_ids:
                    if str(loser) == str(survivor):
                        continue
                    exists = await conn.fetchval("SELECT 1 FROM entities WHERE id = $1", loser)
                    if not exists:
                        continue
                    stats["links_moved"] += await _merge_entity_into(conn, survivor, loser)
                    merged += 1
                if merged:
                    await conn.execute(
                        """
                        INSERT INTO entity_merge_log (action, source_entity_ids, target_entity_id, reason)
                        VALUES ('merge', $1::uuid[], $2, 'deterministic_exact_handle')
                        """,
                        entity_ids, survivor,
                    )
                    stats["handles_converged"] += 1
                    stats["entities_merged"] += merged
    logger.info("Deterministic convergence: %s", stats)
    return stats
