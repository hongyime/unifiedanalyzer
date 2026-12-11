"""Instagram tagged-in relationships from collector.instagram_tagged_in.

Collector emits explicit (tagger -> tagged, platform_post_id) rows.
Analyzer resolves both sides to entities and upserts directed
entity_relationships rows (relationship_type='tagged_in'), idempotently.
No collector writes; bounded by LIMIT + global keyset cursor in
pipeline_state (new rows only; re-runs insert nothing).
"""
from __future__ import annotations

import json
import logging
from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool

logger = logging.getLogger(__name__)

_CURSOR_KEY = "instagram_tagged_in_since_id"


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


def build_tagged_in_rows(
    collector_rows: list[dict[str, Any]],
    entity_by_id: dict[str, str],
) -> list[tuple]:
    rows: list[tuple] = []
    seen: set[tuple[str, str, str]] = set()
    for row in collector_rows:
        tagger_id = str(row.get("tagger_user_id") or "")
        tagged_id = str(row.get("tagged_user_id") or "")
        post_id = str(row.get("platform_post_id") or "")
        if not tagger_id or not tagged_id or not post_id or tagger_id == tagged_id:
            continue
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


async def ingest_instagram_tagged_in(limit: int = 5000) -> dict:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    stats = {"scanned": 0, "relationships": 0, "skipped_unresolved": 0}

    async with analyzer.acquire() as conn:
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
    if not rows:
        return stats

    user_ids: list[str] = []
    usernames: list[str] = []
    for row in rows:
        user_ids.extend([str(row.get("tagger_user_id") or ""), str(row.get("tagged_user_id") or "")])
        usernames.extend([str(row.get("tagger_username") or ""), str(row.get("tagged_username") or "")])

    async with analyzer.acquire() as conn:
        by_id = await _resolve_instagram_entities(conn, user_ids, usernames)
        # Username fallback keys are lowercased usernames; build id map for rows.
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

        rel_rows = build_tagged_in_rows(rows, entity_by_id)
        stats["skipped_unresolved"] = len(rows) - len(rel_rows)
        if rel_rows:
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
        stats["relationships"] = len(rel_rows)

        last_id = str(rows[-1]["row_id"])
        await conn.execute(
            """
            INSERT INTO pipeline_state (key, value, updated_at) VALUES ($1, $2, NOW())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
            """,
            _CURSOR_KEY,
            last_id,
        )
    logger.info("Instagram tagged_in: %s", stats)
    return stats
