"""Strava segment-effort location evidence and shared-segment signals."""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from itertools import combinations
from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.pipeline.location_evidence import upsert_location_evidence_batch

logger = logging.getLogger(__name__)

_MIN_SHARED_OVERLAPS = 2
_MAX_ENTITIES_PER_SEGMENT = 20


def parse_latlng(value: Any) -> tuple[float, float] | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        lat, lng = text.split(",", 1)
        return float(lat), float(lng)
    except (TypeError, ValueError):
        return None


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def shared_segment_signals(efforts: list[dict[str, Any]]) -> list[tuple]:
    by_segment: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for effort in efforts:
        entity_id = str(effort.get("entity_id") or "")
        segment_id = str(effort.get("segment_id") or effort.get("platform_segment_id") or "")
        start_at = _as_datetime(effort.get("start_at"))
        end_at = _as_datetime(effort.get("end_at"))
        if not entity_id or not segment_id or start_at is None or end_at is None or end_at <= start_at:
            continue
        by_segment[segment_id].append({**effort, "entity_id": entity_id, "segment_id": segment_id, "start_at": start_at, "end_at": end_at})

    signals: list[tuple] = []
    for segment_id, rows in by_segment.items():
        entities = sorted({row["entity_id"] for row in rows})
        if len(entities) < 2 or len(entities) > _MAX_ENTITIES_PER_SEGMENT:
            continue
        by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            by_entity[row["entity_id"]].append(row)
        for entity_a, entity_b in combinations(entities, 2):
            overlaps = 0
            for left in by_entity[entity_a]:
                for right in by_entity[entity_b]:
                    if left["start_at"] < right["end_at"] and right["start_at"] < left["end_at"]:
                        overlaps += 1
            if overlaps < _MIN_SHARED_OVERLAPS:
                continue
            segment_name = next((str(row.get("segment_name") or "") for row in rows if row.get("segment_name")), segment_id)
            confidence = round(min(0.85, 0.55 + min(overlaps, 6) * 0.05), 4)
            metadata = json.dumps({"segment_id": segment_id, "segment_name": segment_name, "overlapping_efforts": overlaps})
            signals.append((
                entity_a,
                "shared_segment",
                "strava",
                "strava_segment_efforts",
                "platform_segment_id",
                f"{entity_a}:{entity_b}:{segment_id}",
                "strava",
                entity_b,
                segment_name,
                confidence,
                metadata,
            ))
    return signals


def _effort_interval(row: dict[str, Any]) -> tuple[datetime, datetime] | None:
    started = _as_datetime(row.get("activity_start"))
    if started is None:
        return None
    try:
        start_offset = int(row.get("start_index") or 0)
    except (TypeError, ValueError):
        start_offset = 0
    try:
        elapsed = int(row.get("elapsed_time_s") or 0)
    except (TypeError, ValueError):
        elapsed = 0
    if elapsed <= 0:
        return None
    start_at = started + timedelta(seconds=max(0, start_offset))
    return start_at, start_at + timedelta(seconds=elapsed)


async def analyze_strava_segments() -> dict:
    analyzer = get_analyzer_pool()
    collector = get_collector_pool()
    stats = {
        "efforts_scanned": 0,
        "segment_location_evidence": 0,
        "shared_segment_signals": 0,
    }

    async with analyzer.acquire() as conn:
        links = [dict(r) for r in await conn.fetch(
            "SELECT entity_id::text AS entity_id, platform_id FROM entity_platform_links WHERE source='strava' AND retracted_at IS NULL"
        )]
    athlete_to_entity = {str(r["platform_id"]): str(r["entity_id"]) for r in links}
    if not athlete_to_entity:
        return stats
    athlete_ids: list[int] = []
    for platform_id in athlete_to_entity:
        try:
            athlete_ids.append(int(platform_id))
        except ValueError:
            continue
    if not athlete_ids:
        return stats

    async with collector.acquire() as conn:
        rows = [dict(r) for r in await conn.fetch(
            """
            SELECT e.platform_effort_id, e.platform_activity_id, e.platform_segment_id,
                   e.platform_athlete_id, e.segment_name, e.elapsed_time_s, e.start_index,
                   a.start_date AS activity_start,
                   s.start_latlng, s.end_latlng
            FROM strava_segment_efforts e
            JOIN strava_activities a ON a.platform_activity_id = e.platform_activity_id
            LEFT JOIN strava_segments s ON s.platform_segment_id = e.platform_segment_id
            WHERE e.platform_athlete_id = ANY($1::bigint[])
              AND a.start_date IS NOT NULL
              AND e.elapsed_time_s IS NOT NULL AND e.elapsed_time_s > 0
            ORDER BY a.start_date, e.platform_effort_id
            """,
            athlete_ids,
        )]
    stats["efforts_scanned"] = len(rows)

    efforts: list[dict[str, Any]] = []
    location_groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        entity_id = athlete_to_entity.get(str(row["platform_athlete_id"]))
        interval = _effort_interval(row)
        if not entity_id or interval is None:
            continue
        start_at, end_at = interval
        efforts.append({
            "entity_id": entity_id,
            "segment_id": str(row["platform_segment_id"]),
            "segment_name": row.get("segment_name"),
            "start_at": start_at,
            "end_at": end_at,
        })
        coords = parse_latlng(row.get("start_latlng"))
        if coords:
            key = (entity_id, str(row["platform_segment_id"]))
            current = location_groups.get(key)
            if current is None or start_at < current["occurred_at"]:
                location_groups[key] = {
                    "source": "strava",
                    "evidence_type": "segment_start",
                    "source_table": "strava_segment_efforts",
                    "source_record_id": f"{row['platform_athlete_id']}:{row['platform_segment_id']}",
                    "occurred_at": start_at,
                    "lat": coords[0],
                    "lng": coords[1],
                    "label": row.get("segment_name"),
                    "confidence": 0.75,
                    "payload": {"segment_id": str(row["platform_segment_id"]), "activity_id": str(row["platform_activity_id"])},
                }

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (entity_id, _segment_id), item in location_groups.items():
        grouped[entity_id].append(item)
    async with analyzer.acquire() as conn:
        for entity_id, items in grouped.items():
            stats["segment_location_evidence"] += await upsert_location_evidence_batch(conn, entity_id, items)

    signals = shared_segment_signals(efforts)
    async with analyzer.acquire() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM identity_signals WHERE signal_type = 'shared_segment'")
            if signals:
                await conn.executemany(
                    """
                    INSERT INTO identity_signals (
                        entity_id, signal_type, source_platform, source_table, source_column,
                        source_record_id, target_platform, target_record_id, value, confidence, metadata
                    ) VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb)
                    """,
                    signals,
                )
    stats["shared_segment_signals"] = len(signals)
    logger.info("Strava segments: %s", stats)
    return stats
