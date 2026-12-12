"""Instagram tagged-in relationships from collector.instagram_tagged_in.

Collector emits explicit (tagger -> tagged, platform_post_id) rows.
Analyzer resolves both sides to entities and upserts directed
entity_relationships rows (relationship_type='tagged_in'), idempotently.
No collector writes. Forward scan uses a keyset cursor in pipeline_state;
rows that fail to resolve are parked in an analyzer-side pending table and
retried (bounded, oldest-first) on every run, so they resolve once the
accounts later become entities.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool

logger = logging.getLogger(__name__)

_CURSOR_KEY = "instagram_tagged_in_since_id"
_PENDING_TABLE = "instagram_tagged_in_pending"
_PENDING_DDL = f"""
CREATE TABLE IF NOT EXISTS {_PENDING_TABLE} (
    collector_row_id UUID PRIMARY KEY,
    tagged_username TEXT,
    tagged_user_id TEXT,
    tagger_username TEXT,
    tagger_user_id TEXT,
    platform_post_id TEXT,
    shortcode TEXT,
    source_url TEXT,
    first_seen_at TIMESTAMPTZ,
    attempts INT NOT NULL DEFAULT 0,
    last_attempt_at TIMESTAMPTZ
)
"""


async def _resolve_instagram_entities(conn, user_ids: list[str], usernames: list[str]) -> dict[str, str]:
    clean_ids = sorted({str(v) for v in user_ids if v})
    clean_names = sorted({str(v).lower() for v in usernames if v})
    result: dict[str, str] = {}
    if clean_ids:
        rows = await conn.fetch(
            """
            SELECT platform_id, entity_id::text AS entity_id
            FROM entity_platform_links
            WHERE retracted_at IS NULL AND source = 'instagram' AND platform_id = ANY($1::text[])
            """,
            clean_ids,
        )
        result.update({str(r["platform_id"]): str(r["entity_id"]) for r in rows})
    missing_names = [n for n in clean_names if n not in result]
    if missing_names:
        rows = await conn.fetch(
            """
            SELECT lower(platform_username) AS uname, entity_id::text AS entity_id
            FROM entity_platform_links
            WHERE retracted_at IS NULL AND source = 'instagram' AND lower(platform_username) = ANY($1::text[])
            """,
            missing_names,
        )
        for r in rows:
            result.setdefault(str(r["uname"]), str(r["entity_id"]))
    return result


def _row_participates(row: dict[str, Any]) -> bool:
    tagger_id = str(row.get("tagger_user_id") or "")
    tagged_id = str(row.get("tagged_user_id") or "")
    post_id = str(row.get("platform_post_id") or "")
    return bool(tagger_id and tagged_id and post_id and tagger_id != tagged_id)


def build_tagged_in_rows(
    collector_rows: list[dict[str, Any]],
    entity_by_id: dict[str, str],
) -> list[tuple]:
    rows: list[tuple] = []
    seen: set[tuple[str, str, str]] = set()
    for row in collector_rows:
        if not _row_participates(row):
            continue
        tagger_id = str(row.get("tagger_user_id") or "")
        tagged_id = str(row.get("tagged_user_id") or "")
        post_id = str(row.get("platform_post_id") or "")
        tagger_entity = entity_by_id.get(tagger_id)
        tagged_entity = entity_by_id.get(tagged_id)
        if not tagger_entity or not tagged_entity or tagger_entity == tagged_entity:
            continue
        key = (tagger_entity, tagged_entity, post_id)
        if key in seen:
            continue
        seen.add(key)
        rows.append((
            tagger_entity,
            tagged_entity,
            "tagged_in",
            1,
            False,
            json.dumps([{
                "platform": "instagram",
                "post_id": post_id,
                "tagger_username": row.get("tagger_username"),
                "tagged_username": row.get("tagged_username"),
                "shortcode": row.get("shortcode"),
            }]),
        ))
    return rows


def partition_tagged_rows(
    collector_rows: list[dict[str, Any]],
    entity_by_id: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split into resolved candidates vs still-unresolved (park for retry).

    Rows that were never candidates (missing ids/post, self-pairs) are
    neither: they can never resolve and are dropped permanently.
    """
    resolved: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for row in collector_rows:
        if not _row_participates(row):
            continue
        tagger_entity = entity_by_id.get(str(row.get("tagger_user_id") or ""))
        tagged_entity = entity_by_id.get(str(row.get("tagged_user_id") or ""))
        if tagger_entity and tagged_entity and tagger_entity != tagged_entity:
            resolved.append(row)
        else:
            pending.append(row)
    return resolved, pending


async def _resolve_rows(conn, rows: list[dict[str, Any]]) -> dict[str, str]:
    user_ids: list[str] = []
    usernames: list[str] = []
    for row in rows:
        user_ids.extend([str(row.get("tagger_user_id") or ""), str(row.get("tagged_user_id") or "")])
        usernames.extend([str(row.get("tagger_username") or ""), str(row.get("tagged_username") or "")])
    by_id = await _resolve_instagram_entities(conn, user_ids, usernames)
    entity_by_id: dict[str, str] = {}
    for row in rows:
        for uid_key, name_key in (
            (str(row.get("tagger_user_id") or ""), str(row.get("tagger_username") or "").lower()),
            (str(row.get("tagged_user_id") or ""), str(row.get("tagged_username") or "").lower()),
        ):
            if uid_key in by_id:
                entity_by_id[uid_key] = by_id[uid_key]
            elif name_key in by_id:
                entity_by_id[uid_key] = by_id[name_key]
    return entity_by_id


async def _upsert_relationships(conn, rel_rows: list[tuple]) -> None:
    if not rel_rows:
        return
    async with conn.transaction():
        for a, b, rel_type, weight, cross, sources in rel_rows:
            await conn.execute(
                """
                INSERT INTO entity_relationships
                    (entity_a_id, entity_b_id, relationship_type, weight, cross_platform, sources, last_seen_at, updated_at)
                VALUES ($1::uuid, $2::uuid, $3, $4, $5, $6::jsonb, NOW(), NOW())
                ON CONFLICT (entity_a_id, entity_b_id, relationship_type)
                DO UPDATE SET weight = EXCLUDED.weight,
                              sources = EXCLUDED.sources,
                              last_seen_at = EXCLUDED.last_seen_at,
                              updated_at = NOW()
                """,
                a, b, rel_type, weight, cross, sources,
            )


async def seed_pending_from_history(limit: int = 10000) -> dict:
    """One-time backfill: park already-forward-scanned unresolved rows for retry."""
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        await conn.execute(_PENDING_DDL)
        cursor = await conn.fetchval("SELECT value FROM pipeline_state WHERE key = $1", _CURSOR_KEY)
    async with collector.acquire() as conn:
        rows = [dict(r) for r in await conn.fetch(
            """
            SELECT id::text AS row_id, tagged_username, tagged_user_id,
                   tagger_username, tagger_user_id, platform_post_id,
                   shortcode, source_url, collected_at
            FROM instagram_tagged_in
            WHERE ($1::uuid IS NULL OR id <= $1::uuid)
            ORDER BY id
            LIMIT $2
            """,
            cursor,
            max(1, int(limit)),
        )]
    async with analyzer.acquire() as conn:
        entity_by_id = await _resolve_rows(conn, rows)
        _resolved, pending = partition_tagged_rows(rows, entity_by_id)
        inserted = 0
        for row in pending:
            result = await conn.execute(
                f"""
                INSERT INTO {_PENDING_TABLE}
                    (collector_row_id, tagged_username, tagged_user_id, tagger_username,
                     tagger_user_id, platform_post_id, shortcode, source_url, first_seen_at, attempts, last_attempt_at)
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, 1, NOW())
                ON CONFLICT (collector_row_id) DO NOTHING
                """,
                row["row_id"], row.get("tagged_username"), row.get("tagged_user_id"),
                row.get("tagger_username"), row.get("tagger_user_id"), row.get("platform_post_id"),
                row.get("shortcode"), row.get("source_url"), row.get("collected_at"),
            )
            try:
                inserted += int(str(result).rsplit(" ", 1)[-1])
            except (ValueError, IndexError):
                pass
        remaining = int(await conn.fetchval(f"SELECT count(*) FROM {_PENDING_TABLE}"))
    return {"historical_scanned": len(rows), "seeded_pending": inserted, "pending_remaining": remaining}


async def ingest_instagram_tagged_in(limit: int = 5000, retry_limit: int = 2000) -> dict:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    stats = {
        "scanned": 0,
        "relationships": 0,
        "pending_new": 0,
        "pending_retried": 0,
        "pending_resolved": 0,
        "pending_remaining": 0,
    }

    async with analyzer.acquire() as conn:
        await conn.execute(_PENDING_DDL)
        cursor = await conn.fetchval("SELECT value FROM pipeline_state WHERE key = $1", _CURSOR_KEY)

    async with collector.acquire() as conn:
        rows = [dict(r) for r in await conn.fetch(
            """
            SELECT id::text AS row_id, tagged_username, tagged_user_id,
                   tagger_username, tagger_user_id, platform_post_id,
                   shortcode, source_url, collected_at
            FROM instagram_tagged_in
            WHERE ($1::uuid IS NULL OR id > $1::uuid)
            ORDER BY id
            LIMIT $2
            """,
            cursor,
            max(1, int(limit)),
        )]
    stats["scanned"] = len(rows)

    async with analyzer.acquire() as conn:
        if rows:
            entity_by_id = await _resolve_rows(conn, rows)
            _resolved, pending_new = partition_tagged_rows(rows, entity_by_id)
            rel_rows = build_tagged_in_rows(rows, entity_by_id)
            await _upsert_relationships(conn, rel_rows)
            stats["relationships"] += len(rel_rows)
            stats["pending_new"] = len(pending_new)
            for row in pending_new:
                await conn.execute(
                    f"""
                    INSERT INTO {_PENDING_TABLE}
                        (collector_row_id, tagged_username, tagged_user_id, tagger_username,
                         tagger_user_id, platform_post_id, shortcode, source_url, first_seen_at, attempts, last_attempt_at)
                    VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, 1, NOW())
                    ON CONFLICT (collector_row_id) DO NOTHING
                    """,
                    row["row_id"], row.get("tagged_username"), row.get("tagged_user_id"),
                    row.get("tagger_username"), row.get("tagger_user_id"), row.get("platform_post_id"),
                    row.get("shortcode"), row.get("source_url"), row.get("collected_at"),
                )
            await conn.execute(
                """
                INSERT INTO pipeline_state (key, value, updated_at) VALUES ($1, $2, NOW())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                """,
                _CURSOR_KEY,
                str(rows[-1]["row_id"]),
            )

        pending_rows = [dict(r) for r in await conn.fetch(
            f"""
            SELECT collector_row_id::text AS row_id, tagged_username, tagged_user_id,
                   tagger_username, tagger_user_id, platform_post_id, shortcode, source_url
            FROM {_PENDING_TABLE}
            ORDER BY first_seen_at NULLS FIRST, collector_row_id
            LIMIT $1
            """,
            max(0, int(retry_limit)),
        )]
        stats["pending_retried"] = len(pending_rows)
        if pending_rows:
            entity_by_id = await _resolve_rows(conn, pending_rows)
            resolved_rows, still_pending = partition_tagged_rows(pending_rows, entity_by_id)
            rel_rows = build_tagged_in_rows(resolved_rows, entity_by_id)
            await _upsert_relationships(conn, rel_rows)
            stats["relationships"] += len(rel_rows)
            stats["pending_resolved"] = len(resolved_rows)
            resolved_ids = [str(r["row_id"]) for r in resolved_rows]
            if resolved_ids:
                await conn.execute(
                    f"DELETE FROM {_PENDING_TABLE} WHERE collector_row_id = ANY($1::uuid[])",
                    resolved_ids,
                )
            still_ids = [str(r["row_id"]) for r in still_pending]
            if still_ids:
                await conn.execute(
                    f"UPDATE {_PENDING_TABLE} SET attempts = attempts + 1, last_attempt_at = NOW() WHERE collector_row_id = ANY($1::uuid[])",
                    still_ids,
                )
        stats["pending_remaining"] = int(await conn.fetchval(f"SELECT count(*) FROM {_PENDING_TABLE}"))
    logger.info("Instagram tagged_in: %s", stats)
    return stats
