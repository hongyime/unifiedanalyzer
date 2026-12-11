"""Bluesky DID/handle cache linking into existing entities."""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool

logger = logging.getLogger(__name__)


def _norm_handle(value: Any) -> str:
    return str(value or "").strip().lower().lstrip("@")


def build_bluesky_cache_artifacts(
    cache_rows: list[dict[str, Any]],
    bluesky_by_did: dict[str, str],
    handle_entities: dict[str, set[str]],
) -> tuple[list[tuple[str, str, str]], list[tuple]]:
    links: list[tuple[str, str, str]] = []
    signals: list[tuple] = []
    seen_links: set[tuple[str, str]] = set()
    seen_signals: set[tuple[str, str, str]] = set()
    for row in cache_rows:
        did = str(row.get("did") or "").strip()
        handle = _norm_handle(row.get("handle"))
        if not did or not handle:
            continue
        others = handle_entities.get(handle, set())
        if len(others) != 1:
            continue
        other_entity = next(iter(others))
        bluesky_entity = bluesky_by_did.get(did)
        if bluesky_entity is None:
            key = (other_entity, did)
            if key not in seen_links:
                seen_links.add(key)
                links.append((other_entity, did, handle))
            continue
        if bluesky_entity == other_entity:
            continue
        key = (bluesky_entity, other_entity, did)
        if key in seen_signals:
            continue
        seen_signals.add(key)
        signals.append((
            bluesky_entity,
            "username_exact",
            "bluesky",
            "bluesky_handle_resolution_cache",
            "did",
            f"{did}:{handle}",
            None,
            other_entity,
            handle,
            0.85,
            json.dumps({"did": did, "handle": handle, "source": "bluesky_handle_resolution_cache"}),
        ))
    return links, signals


async def ingest_bluesky_identity(limit: int = 10000) -> dict:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    stats = {"profiles_scanned": 0, "cache_scanned": 0, "links_created": 0, "signals": 0}

    async with collector.acquire() as conn:
        profiles = [dict(r) for r in await conn.fetch(
            "SELECT did, username FROM bluesky_profiles WHERE did IS NOT NULL AND did <> '' ORDER BY username LIMIT $1",
            max(1, int(limit)),
        )]
    stats["profiles_scanned"] = len(profiles)
    dids = [str(p["did"]) for p in profiles]
    handles = sorted({_norm_handle(p["username"]) for p in profiles if p.get("username")})
    if not dids and not handles:
        return stats

    async with collector.acquire() as conn:
        cache_rows = [dict(r) for r in await conn.fetch(
            """
            SELECT handle, did, resolved_at FROM bluesky_handle_resolution_cache
            WHERE did = ANY($1::text[]) OR lower(handle) = ANY($2::text[])
            ORDER BY resolved_at DESC NULLS LAST, handle
            LIMIT $3
            """,
            dids,
            handles,
            max(1, int(limit)),
        )]
    stats["cache_scanned"] = len(cache_rows)
    if not cache_rows:
        return stats

    cache_handles = sorted({_norm_handle(r.get("handle")) for r in cache_rows if _norm_handle(r.get("handle"))})
    cache_dids = sorted({str(r["did"]) for r in cache_rows if r.get("did")})

    async with analyzer.acquire() as conn:
        bluesky_rows = await conn.fetch(
            "SELECT platform_id, entity_id::text AS entity_id FROM entity_platform_links WHERE source='bluesky' AND retracted_at IS NULL AND platform_id = ANY($1::text[])",
            cache_dids,
        )
        handle_rows = await conn.fetch(
            """
            SELECT lower(platform_username) AS handle, entity_id::text AS entity_id
            FROM entity_platform_links
            WHERE retracted_at IS NULL AND source <> 'bluesky'
              AND lower(platform_username) = ANY($1::text[])
            """,
            cache_handles,
        )
    bluesky_by_did = {str(r["platform_id"]): str(r["entity_id"]) for r in bluesky_rows}
    handle_entities: dict[str, set[str]] = defaultdict(set)
    for row in handle_rows:
        handle_entities[_norm_handle(row["handle"])].add(str(row["entity_id"]))

    links, signals = build_bluesky_cache_artifacts(cache_rows, bluesky_by_did, dict(handle_entities))
    if links:
        async with analyzer.acquire() as conn:
            async with conn.transaction():
                for entity_id, did, handle in links:
                    inserted = await conn.fetch(
                        """
                        INSERT INTO entity_platform_links (
                            entity_id, source, platform_id, platform_username, platform_name,
                            confidence, link_method, is_confirmed
                        ) VALUES ($1::uuid, 'bluesky', $2, $3, $3, 0.80, 'bluesky_handle_cache', FALSE)
                        ON CONFLICT (source, platform_id) DO NOTHING
                        RETURNING platform_id
                        """,
                        entity_id,
                        did,
                        handle,
                    )
                    stats["links_created"] += len(inserted)
    if signals:
        source_ids = [str(signal[5]) for signal in signals]
        async with analyzer.acquire() as conn:
            existing = {
                str(r["source_record_id"])
                for r in await conn.fetch(
                    "SELECT source_record_id FROM identity_signals WHERE source_table='bluesky_handle_resolution_cache' AND source_record_id = ANY($1::text[])",
                    source_ids,
                )
            }
            fresh = [signal for signal in signals if str(signal[5]) not in existing]
            if fresh:
                await conn.executemany(
                    """
                    INSERT INTO identity_signals (
                        entity_id, signal_type, source_platform, source_table, source_column,
                        source_record_id, target_platform, target_record_id, value, confidence, metadata
                    ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb)
                    """,
                    fresh,
                )
            stats["signals"] = len(fresh)
    logger.info("Bluesky identity: %s", stats)
    return stats
