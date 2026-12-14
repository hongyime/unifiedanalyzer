"""Single exact-handle convergence for all platforms.

One rule, no special cases: accounts whose usernames normalize to the
same exact handle (lowercase, alphanumerics only, digits kept) are the
same person. The handle must contain a letter, be >= 3 chars, and appear
on <= 10 entities (the resolver's COMMON_USERNAME_ACCOUNTS bound).

When accounts were persisted as *different* entities in earlier runs, the
resolver's link upsert cannot move them (ON CONFLICT never updates
entity_id under the no-auto-merge policy). This module converges them:
re-point links/artifacts to the survivor, retarget signals, delete emptied
entities, log to entity_merge_log. Idempotent.
"""
from __future__ import annotations

import logging

from src.db.connection import get_analyzer_pool
from src.pipeline.merge_decisions import record_merge_decision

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


def normalize_handle(value: object) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def plan_exact_handle_groups(links: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for link in links:
        if link.get("retracted_at") is not None:
            continue
        handle = normalize_handle(link.get("platform_username"))
        if len(handle) < _MIN_HANDLE_LEN or not any(ch.isalpha() for ch in handle):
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
        planned.append({
            "handle": handle,
            "entity_ids": sorted(group["entities"]),
            "links": group["links"],
        })
    return planned


async def _merge_entity_into(conn, survivor, loser) -> tuple[int, list[str], dict, dict]:
    # Snapshot before anything moves: SPEC-01 reversal needs the loser row
    # and the exact link ids that are about to be re-pointed.
    snapshot_row = await conn.fetchrow("SELECT * FROM entities WHERE id = $1", loser)
    snapshot = dict(snapshot_row) if snapshot_row else {}
    link_ids = [
        r["id"]
        for r in await conn.fetch(
            "SELECT id::text AS id FROM entity_platform_links WHERE entity_id = $1", loser
        )
    ]
    moved = len(link_ids)
    artifact_ids: dict[str, dict] = {}
    for table in _ARTIFACT_TABLES:
        rows = await conn.fetch(
            f"SELECT id::text AS id FROM {table} WHERE entity_id = $1 LIMIT 10001", loser
        )
        artifact_ids[table] = {
            "ids": [r["id"] for r in rows[:10000]],
            "truncated": len(rows) > 10000,
        }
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
    return int(moved or 0), link_ids, snapshot, artifact_ids


async def converge_deterministic_pairs(limit: int = 1000) -> dict:
    pool = get_analyzer_pool()
    stats = {"handles_scanned": 0, "handles_converged": 0, "entities_merged": 0, "links_moved": 0}
    async with pool.acquire() as conn:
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
                moved_links: dict[str, list[str]] = {}
                loser_snapshots: dict[str, dict] = {}
                artifact_ids_by_loser: dict[str, dict] = {}
                artifact_truncated = False
                merged_losers: list[str] = []
                for loser in entity_ids:
                    if str(loser) == str(survivor):
                        continue
                    exists = await conn.fetchval("SELECT 1 FROM entities WHERE id = $1", loser)
                    if not exists:
                        continue
                    moved_count, link_ids, snapshot, artifact_ids = await _merge_entity_into(conn, survivor, loser)
                    stats["links_moved"] += moved_count
                    moved_links[str(loser)] = link_ids
                    loser_snapshots[str(loser)] = snapshot
                    artifact_ids_by_loser[str(loser)] = artifact_ids
                    if any(p.get("truncated") for p in artifact_ids.values()):
                        artifact_truncated = True
                    merged_losers.append(str(loser))
                    merged += 1
                if merged:
                    await conn.execute(
                        """
                        INSERT INTO entity_merge_log (action, source_entity_ids, target_entity_id, reason)
                        VALUES ('merge', $1::uuid[], $2, 'deterministic_exact_handle')
                        """,
                        entity_ids, survivor,
                    )
                    await record_merge_decision(
                        conn,
                        kind="deterministic_exact_handle",
                        survivor_id=str(survivor),
                        loser_ids=merged_losers,
                        handle=group["handle"],
                        moved_links=moved_links,
                        loser_snapshots=loser_snapshots,
                        artifact_ids=artifact_ids_by_loser,
                        artifact_truncated=artifact_truncated,
                    )
                    stats["handles_converged"] += 1
                    stats["entities_merged"] += merged
    logger.info("Exact-handle convergence: %s", stats)
    return stats
