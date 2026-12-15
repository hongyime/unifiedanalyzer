"""Fused entity profile read model (T7).

Deterministic aggregation over existing analyzer tables. No new analysis,
no writes. Every section carries provenance {source_tables, count,
computed_at} so empty/insufficient layers are honest.
"""
from __future__ import annotations

import json
from typing import Any

from src.util.face_lookup import face_crop_url, representative_faces
from src.db.connection import get_analyzer_pool, get_collector_pool


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else (str(value) if value is not None else None)


def _section(data: Any, *, source_tables: list[str], count: int = 0, computed_at: Any = None) -> dict[str, Any]:
    return {
        "data": data,
        "count": int(count),
        "source_tables": source_tables,
        "computed_at": _iso(computed_at),
    }


def _decode(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return value
    return value


async def build_entity_profile(entity_id: str) -> dict[str, Any] | None:
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        entity = await conn.fetchrow("SELECT * FROM entities WHERE id = $1::uuid", entity_id)
        if entity is None:
            return None

        links = [dict(r) for r in await conn.fetch(
            """
            SELECT id::text AS id, source, platform_id, platform_username, platform_name,
                   confidence, link_method, is_confirmed, retracted_at, created_at
            FROM entity_platform_links
            WHERE entity_id = $1::uuid
            ORDER BY retracted_at IS NOT NULL, source, platform_username NULLS LAST
            """,
            entity_id,
        )]

        page_ids: set[str] = set()
        page_usernames: set[str] = set()
        try:
            collector = get_collector_pool()
            async with collector.acquire() as cconn:
                pages = await cconn.fetch(
                    "SELECT platform_user_id AS pid, username FROM facebook_profiles WHERE is_person IS FALSE"
                )
            page_ids = {str(r["pid"]) for r in pages}
            page_usernames = {str(r["username"]).lower() for r in pages if r.get("username")}
        except Exception:
            pass

        def is_page(link: dict[str, Any]) -> bool:
            if link.get("source") != "facebook":
                return False
            username = str(link.get("platform_username") or "").lower()
            return str(link.get("platform_id") or "") in page_ids or username in page_usernames

        identity = {
            "id": str(entity["id"]),
            "tier": entity["tier"],
            "canonical_name": entity["canonical_name"],
            "confidence_score": entity["confidence_score"],
            "signal_count": entity["signal_count"],
            "last_seen_at": _iso(entity.get("last_seen_at")),
            "primary_timezone": entity.get("primary_timezone"),
            "primary_face_id": entity.get("primary_face_id"),
            "metadata": _decode(entity.get("metadata")) or {},
            "links": [
                {
                    **{k: (str(v) if k in ("id", "created_at") else v) for k, v in link.items() if k != "retracted_at"},
                    "created_at": _iso(link.get("created_at")),
                    "retracted_at": _iso(link.get("retracted_at")),
                    "account_kind": "page" if is_page(link) else "person",
                    "active": link.get("retracted_at") is None,
                }
                for link in links
            ],
        }

        behavior_row = await conn.fetchrow(
            "SELECT * FROM behavioral_profiles WHERE entity_id = $1::uuid", entity_id
        )
        behavior = _section(dict(behavior_row) if behavior_row else None,
                            source_tables=["behavioral_profiles"], count=1 if behavior_row else 0,
                            computed_at=behavior_row.get("last_computed_at") if behavior_row else None)
        if behavior_row is not None:
            behavior["data"] = {k: _decode(v) for k, v in dict(behavior_row).items()}

        locations = [dict(r) for r in await conn.fetch(
            """
            SELECT source, evidence_type, source_table, source_record_id, occurred_at,
                   lat, lng, label, confidence, status, created_at
            FROM location_evidence
            WHERE entity_id = $1::uuid
            ORDER BY occurred_at DESC NULLS LAST, created_at DESC
            LIMIT 100
            """,
            entity_id,
        )]
        geography = _section(
            [
                {**row, "occurred_at": _iso(row.get("occurred_at")), "created_at": _iso(row.get("created_at"))}
                for row in locations
            ],
            source_tables=["location_evidence", "behavioral_profiles"],
            count=len(locations),
            computed_at=max((r.get("created_at") for r in locations), default=None),
        )

        faces = [dict(r) for r in await conn.fetch(
            """
            SELECT ef.face_id, ef.media_item_id, ef.confidence, ef.method,
                   ef.created_at, f.cluster_id, f.quality_score
            FROM entity_faces ef
            LEFT JOIN facetracker.faces f ON f.id = ef.face_id
            WHERE ef.entity_id = $1::uuid
            ORDER BY ef.confidence DESC NULLS LAST
            LIMIT 50
            """,
            entity_id,
        )]
        rep_faces = await representative_faces(conn, [entity_id])
        face_section = _section(
            {
                "primary_face_id": entity.get("primary_face_id"),
                "representative": rep_faces.get(entity_id),
                "face_crop_url": face_crop_url(rep_faces.get(entity_id)),
                "links": [
                    {**row, "created_at": _iso(row.get("created_at"))} for row in faces
                ],
                "cluster_ids": sorted({int(r["cluster_id"]) for r in faces if r.get("cluster_id") is not None}),
            },
            source_tables=["entity_faces", "facetracker.faces", "entities"],
            count=len(faces),
        )

        sentiment_rows = await conn.fetch(
            """
            SELECT sentiment_label, count(*)::int AS n
            FROM timeline_text_features
            WHERE entity_id = $1::uuid AND sentiment_label IS NOT NULL
            GROUP BY sentiment_label
            ORDER BY n DESC
            """,
            entity_id,
        )
        language_rows = await conn.fetch(
            """
            SELECT language_code, count(*)::int AS n
            FROM timeline_text_features
            WHERE entity_id = $1::uuid AND language_code IS NOT NULL
            GROUP BY language_code
            ORDER BY n DESC
            LIMIT 10
            """,
            entity_id,
        )
        sentiment_total = sum(int(r["n"]) for r in sentiment_rows)
        sentiment = _section(
            {
                "by_label": {str(r["sentiment_label"]): int(r["n"]) for r in sentiment_rows},
                "sample_size": sentiment_total,
                "languages": {str(r["language_code"]): int(r["n"]) for r in language_rows},
                "insufficient_data": sentiment_total == 0,
            },
            source_tables=["timeline_text_features"],
            count=sentiment_total,
        )

        relationships = [dict(r) for r in await conn.fetch(
            """
            SELECT entity_a_id::text AS a, entity_b_id::text AS b, relationship_type,
                   weight, cross_platform, sources, last_seen_at, updated_at
            FROM entity_relationships
            WHERE entity_a_id = $1::uuid OR entity_b_id = $1::uuid
            ORDER BY weight DESC NULLS LAST, updated_at DESC NULLS LAST
            LIMIT 100
            """,
            entity_id,
        )]
        relationships_section = _section(
            [
                {
                    **row,
                    "other_entity_id": row["b"] if row["a"] == str(entity_id) else row["a"],
                    "last_seen_at": _iso(row.get("last_seen_at")),
                    "updated_at": _iso(row.get("updated_at")),
                    "sources": _decode(row.get("sources")),
                }
                for row in relationships
            ],
            source_tables=["entity_relationships"],
            count=len(relationships),
            computed_at=max((r.get("updated_at") for r in relationships), default=None),
        )

        signals = [dict(r) for r in await conn.fetch(
            """
            SELECT signal_type, source_platform, target_platform, target_record_id,
                   value, confidence, created_at, metadata
            FROM identity_signals
            WHERE entity_id = $1::uuid
              AND COALESCE(metadata->>'retracted_at', '') = ''
            ORDER BY confidence DESC NULLS LAST, created_at DESC
            LIMIT 200
            """,
            entity_id,
        )]
        evidence = _section(
            [{**row, "created_at": _iso(row.get("created_at")), "metadata": _decode(row.get("metadata"))} for row in signals],
            source_tables=["identity_signals"],
            count=len(signals),
            computed_at=max((r.get("created_at") for r in signals), default=None),
        )

        recent = [dict(r) for r in await conn.fetch(
            """
            SELECT id::text AS id, source, event_type, source_record_id, occurred_at, title
            FROM timeline_events
            WHERE entity_id = $1::uuid
            ORDER BY occurred_at DESC
            LIMIT 25
            """,
            entity_id,
        )]
        recent_section = _section(
            [{**row, "occurred_at": _iso(row.get("occurred_at"))} for row in recent],
            source_tables=["timeline_events"],
            count=len(recent),
            computed_at=max((r.get("occurred_at") for r in recent), default=None),
        )

    return {
        "entity_id": str(entity_id),
        "identity": _section(identity, source_tables=["entities", "entity_platform_links"], count=len(links), computed_at=entity.get("updated_at")),
        "faces": face_section,
        "geography": geography,
        "behavior": behavior,
        "sentiment_language": sentiment,
        "relationships": relationships_section,
        "evidence": evidence,
        "recent": recent_section,
    }
