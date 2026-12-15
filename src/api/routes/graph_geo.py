"""Graph geo routes/helpers split from graph.py (T05)."""

import logging
import re
from datetime import datetime

from fastapi import APIRouter, Query

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.api.routes.uuid_validation import require_uuid
from src.pipeline.location_evidence import (
    attach_location_evidence_key,
    fetch_location_evidence_statuses,
    is_location_suppressed,
    upsert_location_evidence_batch,
)

router = APIRouter(tags=["graph-part"])
logger = logging.getLogger(__name__)
_WORD_RE = re.compile(r"[A-Za-z]")


def _decode_polyline(s: str) -> list[list[float]]:
    """Decode a Google encoded polyline (strava summary_polyline) -> [[lat,lng]]."""
    points: list[list[float]] = []
    index = lat = lng = 0
    n = len(s)
    while index < n:
        for is_lat in (True, False):
            shift = result = 0
            while True:
                b = ord(s[index]) - 63
                index += 1
                result |= (b & 0x1f) << shift
                shift += 5
                if b < 0x20:
                    break
            d = ~(result >> 1) if (result & 1) else (result >> 1)
            if is_lat:
                lat += d
            else:
                lng += d
        points.append([lat / 1e5, lng / 1e5])
    return points


def _parse_latlng(s) -> list[float] | None:
    if not s:
        return None
    try:
        parts = str(s).strip("[]() ").split(",")
        return [float(parts[0]), float(parts[1])]
    except (ValueError, IndexError):
        return None


def _caption_mentions_place(caption: str | None, place_name: str | None) -> bool:
    if not caption or not place_name:
        return False
    place = str(place_name).strip()
    if len(place) < 4 or not _WORD_RE.search(place):
        return False
    caption_text = str(caption)
    if place.lower() not in caption_text.lower():
        return False
    pattern = re.compile(rf"(?<!\w){re.escape(place)}(?!\w)", re.IGNORECASE)
    return bool(pattern.search(caption_text))


def _as_latlng_list(raw) -> list[list[float]]:
    """strava_gps_streams.latlng -> [[lat,lng],...]. asyncpg may hand back jsonb
    as a str; normalize."""
    import json as _json
    if isinstance(raw, str):
        try:
            raw = _json.loads(raw)
        except (TypeError, ValueError):
            return []
    if not isinstance(raw, list):
        return []
    out = []
    for p in raw:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            out.append([float(p[0]), float(p[1])])
    return out


def _downsample(pts: list, target: int = 120) -> list:
    """Thin a track to ~target points to keep the payload small (full-res Strava
    streams can be thousands of points)."""
    if len(pts) <= target:
        return pts
    step = len(pts) / target
    return [pts[int(i * step)] for i in range(target)] + [pts[-1]]


def _geo_event(item: dict, kind: str) -> dict:
    occurred_at = item.get("occurred_at") or item.get("date")
    points = item.get("points") if isinstance(item.get("points"), list) else []
    start = points[0] if points else None
    end = points[-1] if points else None
    return {
        "kind": kind,
        "evidence_key": item.get("evidence_key"),
        "source": item.get("source"),
        "evidence_type": item.get("evidence_type"),
        "label": item.get("label") or item.get("name"),
        "occurred_at": occurred_at,
        "lat": item.get("lat") if kind == "point" else (start[0] if start else None),
        "lng": item.get("lng") if kind == "point" else (start[1] if start else None),
        "end_lat": end[0] if end else None,
        "end_lng": end[1] if end else None,
        "confidence": item.get("confidence"),
        "status": item.get("status"),
        "source_table": item.get("source_table"),
        "source_record_id": item.get("source_record_id"),
    }


def _geo_events(routes: list[dict], points: list[dict], limit: int = 250) -> list[dict]:
    events = [_geo_event(item, "route") for item in routes]
    events.extend(_geo_event(item, "point") for item in points)
    events.sort(key=lambda event: event.get("occurred_at") or "", reverse=True)
    return events[:limit]


@router.get("/entities/{entity_id}/geo")
async def entity_geo(
    entity_id: str,
    from_date: datetime | None = Query(None, alias="from"),
    to_date: datetime | None = Query(None, alias="to"),
):
    """Geo footprint for the map: Strava route polylines + start points, and
    Instagram tagged-place pins. Reads the collector DB."""
    entity_id = require_uuid(entity_id)
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        links = await conn.fetch(
            "SELECT source, platform_id FROM entity_platform_links WHERE entity_id = $1::uuid", entity_id
        )
    try:
        collector = get_collector_pool()
    except Exception as e:  # noqa: BLE001 - geo source data is collector-owned
        logger.warning("entity_geo collector read skipped: %s", e)
        return {"routes": [], "points": [], "counts": {"routes": 0, "points": 0}, "collector_skipped": True}
    strava_ids = []
    for link in links:
        if link["source"] != "strava" or not link["platform_id"]:
            continue
        try:
            strava_ids.append(int(link["platform_id"]))
        except (TypeError, ValueError):
            continue
    ig_ids = [link["platform_id"] for link in links if link["source"] == "instagram" and link["platform_id"]]
    telegram_ids = [link["platform_id"] for link in links if link["source"] == "telegram" and link["platform_id"]]
    whatsapp_ids = [link["platform_id"] for link in links if link["source"] == "whatsapp" and link["platform_id"]]

    routes: list[dict] = []
    points: list[dict] = []
    ig_place_names: list[str] = []
    ig_caption_rows: list[dict] = []
    async with collector.acquire() as cc:
        if strava_ids:
            strava_filters = ["a.athlete_id = ANY(SELECT id FROM target_athletes)"]
            strava_params: list = [strava_ids]
            if from_date:
                strava_filters.append(f"a.start_date >= ${len(strava_params) + 1}")
                strava_params.append(from_date)
            if to_date:
                strava_filters.append(f"a.start_date <= ${len(strava_params) + 1}")
                strava_params.append(to_date)
            # Prefer full-res gps_streams.latlng; fall back to the (now
            # backfilled) summary_polyline so activities with only the overview
            # line still render.
            acts = await cc.fetch(f"""
                WITH target_athletes AS (
                    SELECT id
                    FROM strava_athletes
                    WHERE platform_athlete_id = ANY($1::bigint[])
                )
                SELECT a.platform_activity_id, a.name, a.start_date, a.type, a.start_latlng, a.summary_polyline,
                       s.latlng::text AS latlng
                FROM strava_activities a
                LEFT JOIN strava_gps_streams s ON s.activity_id = a.id
                WHERE {' AND '.join(strava_filters)}
                  AND (s.latlng IS NOT NULL
                       OR (a.summary_polyline IS NOT NULL AND a.summary_polyline <> ''))
                ORDER BY a.start_date DESC NULLS LAST LIMIT 100
            """, *strava_params)
            for r in acts:
                track = _as_latlng_list(r["latlng"]) if r["latlng"] else _decode_polyline(r["summary_polyline"] or "")
                pts = _downsample(track)
                if len(pts) >= 2:
                    routes.append({"name": r["name"], "type": r["type"],
                                   "date": r["start_date"].isoformat() if r["start_date"] else None,
                                   "source": "strava",
                                   "evidence_type": "route_polyline",
                                   "confidence": 0.9 if r["latlng"] else 0.75,
                                   "source_table": "strava_activities",
                                   "source_record_id": str(r["platform_activity_id"]),
                                   "points": pts})
                sp = _parse_latlng(r["start_latlng"])
                if sp:
                    points.append({
                        "lat": sp[0],
                        "lng": sp[1],
                        "label": r["name"],
                        "source": "strava",
                        "evidence_type": "gps_start",
                        "confidence": 0.7,
                        "source_table": "strava_activities",
                        "source_record_id": str(r["platform_activity_id"]),
                        "occurred_at": r["start_date"].isoformat() if r["start_date"] else None,
                    })
        if ig_ids:
            ig_filters = ["pr.platform_user_id::text = ANY($1::text[])", "p.location_lat IS NOT NULL"]
            ig_params: list = [ig_ids]
            if from_date:
                ig_filters.append(f"p.platform_created_at >= ${len(ig_params) + 1}")
                ig_params.append(from_date)
            if to_date:
                ig_filters.append(f"p.platform_created_at <= ${len(ig_params) + 1}")
                ig_params.append(to_date)
            posts = await cc.fetch(f"""
                SELECT p.platform_post_id, p.location_name, p.location_lat, p.location_lng, p.platform_created_at
                FROM instagram_posts p
                JOIN instagram_profiles pr ON pr.id = p.profile_id
                WHERE {' AND '.join(ig_filters)}
                ORDER BY p.platform_created_at DESC NULLS LAST LIMIT 300
            """, *ig_params)
            for p in posts:
                points.append({
                    "lat": float(p["location_lat"]),
                    "lng": float(p["location_lng"]),
                    "label": p["location_name"],
                    "source": "instagram",
                    "evidence_type": "venue_tag",
                    "confidence": 0.75,
                    "source_table": "instagram_posts",
                    "source_record_id": str(p["platform_post_id"]),
                    "occurred_at": p["platform_created_at"].isoformat() if p["platform_created_at"] else None,
                })
            # IG stores only place NAMES (no coords); collect them to resolve via
            # the geocode cache below.
            named_filters = ["pr.platform_user_id::text = ANY($1::text[])", "p.location_name IS NOT NULL", "p.location_name <> ''"]
            named_params: list = [ig_ids]
            if from_date:
                named_filters.append(f"p.platform_created_at >= ${len(named_params) + 1}")
                named_params.append(from_date)
            if to_date:
                named_filters.append(f"p.platform_created_at <= ${len(named_params) + 1}")
                named_params.append(to_date)
            named = await cc.fetch(f"""
                SELECT DISTINCT p.location_name
                FROM instagram_posts p
                JOIN instagram_profiles pr ON pr.id = p.profile_id
                WHERE {' AND '.join(named_filters)}
                LIMIT 500
            """, *named_params)
            ig_place_names = [r["location_name"] for r in named]

            caption_filters = ["pr.platform_user_id::text = ANY($1::text[])", "p.caption IS NOT NULL", "p.caption <> ''"]
            caption_params: list = [ig_ids]
            if from_date:
                caption_filters.append(f"p.platform_created_at >= ${len(caption_params) + 1}")
                caption_params.append(from_date)
            if to_date:
                caption_filters.append(f"p.platform_created_at <= ${len(caption_params) + 1}")
                caption_params.append(to_date)
            captions = await cc.fetch(f"""
                SELECT p.platform_post_id, p.caption, p.platform_created_at
                FROM instagram_posts p
                JOIN instagram_profiles pr ON pr.id = p.profile_id
                WHERE {' AND '.join(caption_filters)}
                ORDER BY p.platform_created_at DESC NULLS LAST
                LIMIT 300
            """, *caption_params)
            ig_caption_rows = [dict(row) for row in captions]
        if telegram_ids:
            tg_filters = ["u.platform_user_id = ANY($1::text[])"]
            tg_params: list = [telegram_ids]
            if from_date:
                tg_filters.append(f"m.platform_created_at >= ${len(tg_params) + 1}")
                tg_params.append(from_date)
            if to_date:
                tg_filters.append(f"m.platform_created_at <= ${len(tg_params) + 1}")
                tg_params.append(to_date)
            loc_rows = await cc.fetch(f"""
                SELECT m.platform_message_id, l.latitude, l.longitude,
                       COALESCE(NULLIF(l.venue_title, ''), NULLIF(l.venue_address, ''), LEFT(COALESCE(m.text, m.caption, ''), 120)) AS label,
                       m.platform_created_at
                FROM telegram_message_locations l
                JOIN telegram_messages m ON m.platform_message_id = l.platform_message_id
                JOIN telegram_users u ON u.id = m.sender_id
                WHERE {' AND '.join(tg_filters)}
                ORDER BY m.platform_created_at DESC NULLS LAST
                LIMIT 200
            """, *tg_params)
            for row in loc_rows:
                points.append({
                    "lat": float(row["latitude"]),
                    "lng": float(row["longitude"]),
                    "label": row["label"],
                    "source": "telegram",
                    "evidence_type": "message_location",
                    "confidence": 0.9,
                    "source_table": "telegram_message_locations",
                    "source_record_id": str(row["platform_message_id"]),
                    "occurred_at": row["platform_created_at"].isoformat() if row["platform_created_at"] else None,
                })
        if whatsapp_ids:
            wa_filters = ["u.platform_user_id = ANY($1::text[])"]
            wa_params: list = [whatsapp_ids]
            if from_date:
                wa_filters.append(f"m.timestamp >= ${len(wa_params) + 1}")
                wa_params.append(from_date)
            if to_date:
                wa_filters.append(f"m.timestamp <= ${len(wa_params) + 1}")
                wa_params.append(to_date)
            wa_rows = await cc.fetch(f"""
                SELECT m.platform_message_id, l.latitude, l.longitude,
                       COALESCE(NULLIF(l.name, ''), NULLIF(l.address, ''), LEFT(COALESCE(m.text, ''), 120)) AS label,
                       m.timestamp
                FROM whatsapp_message_locations l
                JOIN whatsapp_messages m ON m.platform_message_id = l.platform_message_id
                JOIN whatsapp_users u ON u.id = m.sender_id
                WHERE {' AND '.join(wa_filters)}
                ORDER BY m.timestamp DESC NULLS LAST
                LIMIT 200
            """, *wa_params)
            for row in wa_rows:
                points.append({
                    "lat": float(row["latitude"]),
                    "lng": float(row["longitude"]),
                    "label": row["label"],
                    "source": "whatsapp",
                    "evidence_type": "message_location",
                    "confidence": 0.9,
                    "source_table": "whatsapp_message_locations",
                    "source_record_id": str(row["platform_message_id"]),
                    "occurred_at": row["timestamp"].isoformat() if row["timestamp"] else None,
                })

    # Geocoded IG place-name pins (cache lives in the analyzer DB).
    if ig_place_names:
        async with analyzer.acquire() as conn:
            geo = await conn.fetch(
                "SELECT place_name, lat, lng FROM geocode_cache "
                "WHERE status = 'ok' AND place_name = ANY($1::text[])", ig_place_names)
        for g in geo:
            points.append({
                "lat": g["lat"],
                "lng": g["lng"],
                "label": g["place_name"],
                "source": "instagram",
                "evidence_type": "venue_geocode",
                "confidence": 0.55,
                "source_table": "geocode_cache",
                "source_record_id": g["place_name"],
                "occurred_at": None,
            })

    # Caption-derived pins are deliberately conservative: only exact mentions
    # of places already resolved in geocode_cache become low-confidence points.
    if ig_caption_rows:
        async with analyzer.acquire() as conn:
            caption_places = await conn.fetch(
                """
                SELECT place_name, lat, lng
                FROM geocode_cache
                WHERE status = 'ok'
                  AND char_length(place_name) >= 4
                LIMIT 2000
                """
            )
        emitted = 0
        for row in ig_caption_rows:
            caption = row.get("caption")
            for place in caption_places:
                if not _caption_mentions_place(caption, place["place_name"]):
                    continue
                points.append({
                    "lat": place["lat"],
                    "lng": place["lng"],
                    "label": place["place_name"],
                    "source": "instagram",
                    "evidence_type": "caption_derived",
                    "confidence": 0.35,
                    "source_table": "instagram_posts",
                    "source_record_id": str(row["platform_post_id"]),
                    "occurred_at": row["platform_created_at"].isoformat() if row["platform_created_at"] else None,
                    "kind": "caption_derived",
                    "payload": {
                        "derivation": "caption_exact_geocache_match",
                        "matched_place": place["place_name"],
                        "caption_preview": str(caption or "")[:240],
                    },
                })
                emitted += 1
                if emitted >= 100:
                    break
            if emitted >= 100:
                break

    # Drive-original EXIF GPS is analyzer-owned and attributed through the face
    # bridge. Keep it in the same map payload as collector-sourced evidence.
    async with analyzer.acquire() as conn:
        try:
            drive_rows = await conn.fetch("""
                SELECT DISTINCT ma.media_item_id, ma.gps_lat, ma.gps_lon, ma.taken_at
                FROM media_analysis ma
                JOIN facetracker.images i ON i.file_hash = ma.media_item_id
                JOIN facetracker.faces f ON f.image_id = i.id
                JOIN public.entity_faces ef ON ef.face_id = f.id
                WHERE ef.entity_id = $1::uuid
                  AND ma.analysis_type = 'exif_gps'
                  AND ma.gps_lat IS NOT NULL
                  AND ma.gps_lon IS NOT NULL
                ORDER BY ma.taken_at DESC NULLS LAST
                LIMIT 300
            """, entity_id)
        except Exception as exc:  # noqa: BLE001 - facetracker may be unavailable in tests/scratch DBs
            logger.debug("entity_geo drive EXIF read skipped: %s", exc)
            drive_rows = []
    for row in drive_rows:
        points.append({
            "lat": float(row["gps_lat"]),
            "lng": float(row["gps_lon"]),
            "label": row["media_item_id"],
            "source": "drive",
            "evidence_type": "exif_gps",
            "confidence": 0.85,
            "source_table": "media_analysis",
            "source_record_id": str(row["media_item_id"]),
            "occurred_at": row["taken_at"].isoformat() if row["taken_at"] else None,
        })

    routes = [attach_location_evidence_key(entity_id, item) for item in routes]
    points = [attach_location_evidence_key(entity_id, item) for item in points]
    evidence_keys = [item["evidence_key"] for item in [*routes, *points] if item.get("evidence_key")]
    async with analyzer.acquire() as conn:
        await upsert_location_evidence_batch(conn, entity_id, [*routes, *points])
        statuses = await fetch_location_evidence_statuses(conn, evidence_keys)

    suppressed = 0
    visible_routes: list[dict] = []
    for item in routes:
        status = statuses.get(item.get("evidence_key"), {})
        item.update(status)
        if is_location_suppressed(item.get("status")):
            suppressed += 1
            continue
        visible_routes.append(item)
    visible_points: list[dict] = []
    for item in points:
        status = statuses.get(item.get("evidence_key"), {})
        item.update(status)
        if is_location_suppressed(item.get("status")):
            suppressed += 1
            continue
        visible_points.append(item)
    routes = visible_routes
    points = visible_points

    evidence_counts: dict[str, int] = {}
    for item in [*routes, *points]:
        key = str(item.get("evidence_type") or "unknown")
        evidence_counts[key] = evidence_counts.get(key, 0) + 1
    events = _geo_events(routes, points)
    return {"routes": routes, "points": points,
            "events": events,
            "counts": {"routes": len(routes), "points": len(points),
                       "events": len(events), "evidence_types": evidence_counts, "suppressed": suppressed}}


@router.get("/entities/{entity_id}/geo/quality")
async def entity_geo_quality(entity_id: str):
    entity_id = require_uuid(entity_id)
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        rows = await conn.fetch("""
            SELECT source,
                   COALESCE(evidence_type, 'unknown') AS evidence_type,
                   COALESCE(status, 'active') AS status,
                   count(*)::int AS n,
                   round(avg(confidence)::numeric, 3) AS avg_confidence,
                   min(occurred_at) AS first_seen,
                   max(occurred_at) AS last_seen
            FROM location_evidence
            WHERE entity_id = $1::uuid
            GROUP BY source, COALESCE(evidence_type, 'unknown'), COALESCE(status, 'active')
            ORDER BY n DESC, source, evidence_type
        """, entity_id)
        weak = await conn.fetch("""
            SELECT evidence_key, source, evidence_type, status, label,
                   confidence, occurred_at, source_table, source_record_id
            FROM location_evidence
            WHERE entity_id = $1::uuid
              AND (COALESCE(confidence, 0) < 0.45 OR COALESCE(status, 'active') <> 'active')
            ORDER BY occurred_at DESC NULLS LAST
            LIMIT 20
        """, entity_id)
    return {
        "entity_id": entity_id,
        "groups": [
            {
                "source": r["source"],
                "evidence_type": r["evidence_type"],
                "status": r["status"],
                "count": r["n"],
                "avg_confidence": float(r["avg_confidence"]) if r["avg_confidence"] is not None else None,
                "first_seen": r["first_seen"].isoformat() if r["first_seen"] else None,
                "last_seen": r["last_seen"].isoformat() if r["last_seen"] else None,
            }
            for r in rows
        ],
        "weak_samples": [
            {
                "evidence_key": r["evidence_key"],
                "source": r["source"],
                "evidence_type": r["evidence_type"],
                "status": r["status"],
                "label": r["label"],
                "confidence": r["confidence"],
                "occurred_at": r["occurred_at"].isoformat() if r["occurred_at"] else None,
                "source_table": r["source_table"],
                "source_record_id": r["source_record_id"],
            }
            for r in weak
        ],
    }


