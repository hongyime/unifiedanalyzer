"""Deterministic entity convergence for Meta-guaranteed IG<->Threads pairs.

Instagram handles are globally unique and a Threads handle IS that handle, so
an exact strict-handle IG+Threads pair is the same person by construction.
When both accounts were persisted as *different* entities in earlier runs,
the resolver's link upsert cannot move them (ON CONFLICT never updates
entity_id under the no-auto-merge policy). This module converges them:
re-point one entity's links/artifacts to the survivor, retarget signals,
delete the emptied entity, and log to entity_merge_log. Idempotent.
"""
from __future__ import annotations

import logging

from src.db.connection import get_analyzer_pool

logger = logging.getLogger(__name__)


async def converge_deterministic_pairs(limit: int = 500) -> dict:
    pool = get_analyzer_pool()
    stats = {"pairs_scanned": 0, "pairs_converged": 0, "links_moved": 0}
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
                moved = await conn.fetchval(
                    "SELECT count(*) FROM entity_platform_links WHERE entity_id = $1", loser
                )
                # Move links first; unique (source, platform_id) cannot collide
                # because the survivor does not yet own the loser's accounts.
                await conn.execute(
                    "UPDATE entity_platform_links SET entity_id = $1, updated_at = NOW() WHERE entity_id = $2",
                    survivor, loser,
                )
                await conn.execute(
                    "UPDATE timeline_events SET entity_id = $1 WHERE entity_id = $2", survivor, loser
                )
                await conn.execute(
                    "UPDATE alerts SET entity_id = $1 WHERE entity_id = $2", survivor, loser
                )
                await conn.execute(
                    "UPDATE identity_signals SET entity_id = $1 WHERE entity_id = $2", survivor, loser
                )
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
                await conn.execute("DELETE FROM entities WHERE id = $1", loser)
                await conn.execute(
                    """
                    INSERT INTO entity_merge_log (action, source_entity_ids, target_entity_id, reason)
                    VALUES ('merge', $1::uuid[], $2, 'deterministic_instagram_threads_linked')
                    """,
                    [ig_entity, th_entity], survivor,
                )
                stats["pairs_converged"] += 1
                stats["links_moved"] += int(moved or 0)
    logger.info("Deterministic IG<->Threads convergence: %s", stats)
    return stats
