"""Telegram message-location enrichment into timeline metadata + location evidence."""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime
from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.pipeline.location_evidence import upsert_location_evidence_batch

logger = logging.getLogger(__name__)


def location_metadata(row: dict[str, Any]) -> dict[str, Any]:
    metadata = {
        "chat_id": str(row["chat_id"]) if row.get("chat_id") is not None else None,
        "platform_message_id": str(row.get("platform_message_id") or ""),
        "latitude": row.get("latitude"),
        "longitude": row.get("longitude"),
        "is_live": bool(row.get("is_live")),
        "venue_title": row.get("venue_title"),
        "venue_address": row.get("venue_address"),
        "location_source_table": "telegram_message_locations",
        "location_source_record_id": str(row.get("id") or ""),
    }
    return {key: value for key, value in metadata.items() if value not in (None, "")}


def location_evidence_item(row: dict[str, Any], entity_id: str) -> dict[str, Any] | None:
    lat = row.get("latitude")
    lng = row.get("longitude")
    label = row.get("venue_title") or row.get("venue_address")
    if lat is None and lng is None and not label:
        return None
    occurred_at = row.get("platform_created_at") or row.get("collected_at")
    return {
        "source": "telegram",
        "evidence_type": "gps" if lat is not None and lng is not None else "venue_tag",
        "source_table": "telegram_message_locations",
        "source_record_id": str(row["id"]),
        "occurred_at": occurred_at,
        "lat": lat,
        "lng": lng,
        "label": label,
        "confidence": 0.95 if row.get("is_live") else 0.85,
        "payload": {
            "platform_message_id": str(row.get("platform_message_id") or ""),
            "chat_id": str(row.get("chat_id") or ""),
            "venue_title": row.get("venue_title"),
            "venue_address": row.get("venue_address"),
            "is_live": bool(row.get("is_live")),
        },
    }


async def ingest_telegram_locations(limit: int = 10000) -> dict:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    stats = {"locations_scanned": 0, "timeline_events_updated": 0, "location_evidence": 0}

    async with collector.acquire() as conn:
        rows = [dict(r) for r in await conn.fetch(
            """
            SELECT l.id, l.platform_message_id, l.chat_id, l.latitude, l.longitude,
                   l.is_live, l.venue_title, l.venue_address, l.collected_at,
                   m.platform_created_at,
                   u.platform_user_id AS sender_platform_id,
                   u.username AS sender_username
            FROM telegram_message_locations l
            JOIN telegram_messages m
              ON m.platform_message_id = l.platform_message_id AND m.chat_id = l.chat_id
            LEFT JOIN telegram_users u ON u.id = m.sender_id
            ORDER BY l.collected_at, l.id
            LIMIT $1
            """,
            max(1, int(limit)),
        )]
    stats["locations_scanned"] = len(rows)

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    async with analyzer.acquire() as conn:
        for row in rows:
            entity_id = None
            sender_id = row.get("sender_platform_id")
            sender_username = row.get("sender_username")
            if sender_id or sender_username:
                entity_id = await conn.fetchval(
                    """
                    SELECT entity_id::text FROM entity_platform_links
                    WHERE retracted_at IS NULL AND source = 'telegram'
                      AND (platform_id = $1 OR lower(platform_username) = lower($2))
                    LIMIT 1
                    """,
                    str(sender_id) if sender_id is not None else None,
                    sender_username,
                )
            metadata = location_metadata(row)
            await conn.execute(
                """
                UPDATE timeline_events
                SET metadata = COALESCE(metadata, '{}'::jsonb) || $3::jsonb
                WHERE source = 'telegram'
                  AND event_type = 'MESSAGE_SENT'
                  AND source_record_id = $1
                  AND (metadata->>'chat_id' IS NULL OR metadata->>'chat_id' = $2)
                """,
                str(row["platform_message_id"]),
                str(row["chat_id"]) if row.get("chat_id") is not None else None,
                json.dumps(metadata),
            )
            stats["timeline_events_updated"] += 1
            if entity_id:
                item = location_evidence_item(row, str(entity_id))
                if item:
                    grouped[str(entity_id)].append(item)
        for entity_id, items in grouped.items():
            stats["location_evidence"] += await upsert_location_evidence_batch(conn, entity_id, items)
    logger.info("Telegram locations: %s", stats)
    return stats
