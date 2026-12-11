"""Conservative Airbnb host linking, review timeline events, listing locations."""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.pipeline.location_evidence import upsert_location_evidence_batch

logger = logging.getLogger(__name__)
LINK_METHOD = "airbnb_name_match"
LINK_CONFIDENCE = 0.70


def _norm(value: Any) -> str:
    return "".join(ch for ch in str(value or "").lower() if ch.isalnum())


def match_hosts(hosts: list[dict[str, Any]], links: list[dict[str, Any]]) -> dict[str, str]:
    by_key: dict[str, set[str]] = defaultdict(set)
    for link in links:
        entity_id = str(link.get("entity_id") or "")
        if not entity_id:
            continue
        for field in ("platform_name", "platform_username"):
            key = _norm(link.get(field))
            if len(key) >= 5:
                by_key[key].add(entity_id)
    matched: dict[str, str] = {}
    for host in hosts:
        host_id = str(host.get("host_id") or "")
        key = _norm(host.get("display_name"))
        entities = by_key.get(key, set())
        if host_id and len(key) >= 5 and len(entities) == 1:
            matched[host_id] = next(iter(entities))
    return matched


async def ingest_airbnb(limit: int = 10000) -> dict:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    stats = {
        "hosts_scanned": 0,
        "hosts_matched": 0,
        "links_created": 0,
        "reviews_scanned": 0,
        "timeline_events": 0,
        "listing_locations": 0,
    }

    async with collector.acquire() as conn:
        hosts = [dict(r) for r in await conn.fetch(
            "SELECT host_id, display_name, avatar_url, profile_url FROM airbnb_hosts ORDER BY host_id LIMIT $1",
            max(1, int(limit)),
        )]
    stats["hosts_scanned"] = len(hosts)

    async with analyzer.acquire() as conn:
        links = [dict(r) for r in await conn.fetch(
            "SELECT entity_id::text AS entity_id, platform_name, platform_username FROM entity_platform_links "
            "WHERE retracted_at IS NULL AND (platform_name IS NOT NULL OR platform_username IS NOT NULL)"
        )]
    matched = match_hosts(hosts, links)
    stats["hosts_matched"] = len(matched)
    host_by_id = {str(h["host_id"]): h for h in hosts}

    async with analyzer.acquire() as conn:
        async with conn.transaction():
            for host_id, entity_id in matched.items():
                host = host_by_id[host_id]
                inserted = await conn.fetch(
                    """
                    INSERT INTO entity_platform_links (
                        entity_id, source, platform_id, platform_username, platform_name,
                        confidence, link_method, is_confirmed
                    ) VALUES ($1::uuid, 'airbnb', $2, $3, $4, $5, $6, FALSE)
                    ON CONFLICT (source, platform_id) DO NOTHING
                    RETURNING platform_id
                    """,
                    entity_id,
                    host_id,
                    host.get("display_name"),
                    host.get("display_name"),
                    LINK_CONFIDENCE,
                    LINK_METHOD,
                )
                stats["links_created"] += len(inserted)

    async with collector.acquire() as conn:
        reviews = [dict(r) for r in await conn.fetch(
            """
            SELECT r.review_id, r.listing_id, r.reviewer_id, r.review_date, r.rating,
                   r.comments, r.collected_at, l.title AS listing_title, l.host_id
            FROM airbnb_reviews r
            LEFT JOIN airbnb_listings l ON l.listing_id = r.listing_id
            ORDER BY COALESCE(r.review_date, r.collected_at) DESC, r.review_id
            LIMIT $1
            """,
            max(1, int(limit)),
        )]
        listings = [dict(r) for r in await conn.fetch(
            "SELECT listing_id, host_id, title, location, collected_at FROM airbnb_listings ORDER BY listing_id LIMIT $1",
            max(1, int(limit)),
        )]
    stats["reviews_scanned"] = len(reviews)

    reviewer_ids = sorted({str(r["reviewer_id"]) for r in reviews if r.get("reviewer_id")})
    reviewer_entities: dict[str, str] = {}
    if reviewer_ids:
        async with analyzer.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT platform_id, entity_id::text AS entity_id FROM entity_platform_links
                WHERE retracted_at IS NULL AND platform_id = ANY($1::text[])
                """,
                reviewer_ids,
            )
            reviewer_entities = {str(r["platform_id"]): str(r["entity_id"]) for r in rows}

    timeline_rows: list[tuple] = []
    for review in reviews:
        occurred_at = review.get("review_date") or review.get("collected_at")
        if occurred_at is None:
            continue
        metadata = {
            "listing_id": str(review.get("listing_id") or ""),
            "host_id": str(review.get("host_id") or ""),
            "reviewer_id": str(review.get("reviewer_id") or ""),
            "rating": review.get("rating"),
        }
        timeline_rows.append((
            reviewer_entities.get(str(review.get("reviewer_id") or "")),
            "airbnb",
            "REVIEW",
            str(review["review_id"]),
            occurred_at,
            (review.get("listing_title") or review.get("comments") or "")[:200],
            json.dumps({k: v for k, v in metadata.items() if v not in (None, "")}, default=str),
        ))
    if timeline_rows:
        async with analyzer.acquire() as conn:
            await conn.executemany(
                """
                INSERT INTO timeline_events
                    (entity_id, source, event_type, source_record_id, occurred_at, title, metadata)
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7::jsonb)
                ON CONFLICT (source, event_type, source_record_id, occurred_at)
                DO UPDATE SET
                    entity_id = COALESCE(EXCLUDED.entity_id, timeline_events.entity_id),
                    title = EXCLUDED.title,
                    metadata = EXCLUDED.metadata
                """,
                timeline_rows,
            )
    stats["timeline_events"] = len(timeline_rows)

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for listing in listings:
        entity_id = matched.get(str(listing.get("host_id") or ""))
        location = str(listing.get("location") or "").strip()
        if entity_id and location:
            grouped[entity_id].append({
                "source": "airbnb",
                "evidence_type": "listing_location",
                "source_table": "airbnb_listings",
                "source_record_id": str(listing["listing_id"]),
                "occurred_at": listing.get("collected_at"),
                "label": location,
                "confidence": 0.5,
                "payload": {"host_id": str(listing.get("host_id") or ""), "listing_id": str(listing["listing_id"])},
            })
    async with analyzer.acquire() as conn:
        for entity_id, items in grouped.items():
            stats["listing_locations"] += await upsert_location_evidence_batch(conn, entity_id, items)
    logger.info("Airbnb ingest: %s", stats)
    return stats
