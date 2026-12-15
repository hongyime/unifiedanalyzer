import logging
import re
from datetime import datetime

from fastapi import APIRouter, Query

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.util.face_lookup import representative_faces, face_crop_url
from src.api.routes.uuid_validation import require_uuid
from src.merge_candidates import merge_candidate_min_weight
from src.pipeline.relationship_confidence import confidence_bucket
from src.pipeline.location_evidence import (
    attach_location_evidence_key,
    fetch_location_evidence_statuses,
    is_location_suppressed,
    upsert_location_evidence_batch,
)

router = APIRouter(tags=["graph"])
logger = logging.getLogger(__name__)
_WORD_RE = re.compile(r"[A-Za-z]")


@router.get("/graph/path")
async def graph_path(
    from_entity_id: str,
    to_entity_id: str,
    max_hops: int = Query(3, ge=1, le=4),
    include_context_only: bool = False,
    confidence_bucket_filter: str | None = Query(None, alias="confidence_bucket"),
    relationship_type: str | None = None,
    source: str | None = None,
):
    from_entity_id = require_uuid(from_entity_id)
    to_entity_id = require_uuid(to_entity_id)
    if not isinstance(confidence_bucket_filter, str):
        confidence_bucket_filter = None
    min_weight = 0 if include_context_only else 2
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        path = await conn.fetchrow(
            """
            WITH RECURSIVE edges AS (
                SELECT id, entity_a_id, entity_b_id, relationship_type, weight, cross_platform
                FROM entity_relationships
                WHERE entity_a_id IS NOT NULL
                  AND entity_b_id IS NOT NULL
                  AND ($4::boolean OR weight >= $5)
                  AND ($6::text IS NULL OR relationship_type = $6)
                  AND ($7::text IS NULL OR sources::text ILIKE ('%' || $7 || '%'))
                UNION ALL
                SELECT id, entity_b_id AS entity_a_id, entity_a_id AS entity_b_id,
                       relationship_type, weight, cross_platform
                FROM entity_relationships
                WHERE entity_a_id IS NOT NULL
                  AND entity_b_id IS NOT NULL
                  AND ($4::boolean OR weight >= $5)
                  AND ($6::text IS NULL OR relationship_type = $6)
                  AND ($7::text IS NULL OR sources::text ILIKE ('%' || $7 || '%'))
            ),
            paths AS (
                SELECT ARRAY[e.id] AS edge_ids,
                       ARRAY[e.entity_a_id, e.entity_b_id] AS node_ids,
                       e.entity_b_id AS current_entity_id,
                       1 AS depth
                FROM edges e
                WHERE e.entity_a_id = $1::uuid
                UNION ALL
                SELECT p.edge_ids || e.id,
                       p.node_ids || e.entity_b_id,
                       e.entity_b_id,
                       p.depth + 1
                FROM paths p
                JOIN edges e ON e.entity_a_id = p.current_entity_id
                WHERE p.depth < $3
                  AND NOT e.entity_b_id = ANY(p.node_ids)
            )
            SELECT edge_ids
            FROM paths
            WHERE current_entity_id = $2::uuid
            ORDER BY depth
            LIMIT 1
            """,
            from_entity_id,
            to_entity_id,
            max_hops,
            include_context_only,
            min_weight,
            relationship_type,
            source,
        )
        if not path:
            return {"path": [], "hops": 0, "found": False}
        rows = await conn.fetch(
            """
            SELECT id, entity_a_id, entity_b_id, relationship_type, weight,
                   cross_platform, sources, last_seen_at
            FROM entity_relationships
            WHERE id = ANY($1::uuid[])
            """,
            path["edge_ids"],
        )
    by_id = {str(row["id"]): _relationship_row(row) for row in rows}
    ordered = [by_id[str(edge_id)] for edge_id in path["edge_ids"] if str(edge_id) in by_id]
    if confidence_bucket_filter and any(edge["confidence_bucket"] != confidence_bucket_filter for edge in ordered):
        return {"path": [], "hops": 0, "found": False}
    return {"path": ordered, "hops": len(ordered), "found": bool(ordered)}


@router.get("/graph/pivots/{entity_id}")
async def graph_pivots(
    entity_id: str,
    include_context_only: bool = False,
    confidence_bucket_filter: str | None = Query(None, alias="confidence_bucket"),
    relationship_type: str | None = None,
    source: str | None = None,
):
    entity_id = require_uuid(entity_id)
    if not isinstance(confidence_bucket_filter, str):
        confidence_bucket_filter = None
    min_weight = 0 if include_context_only else 2
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT id, entity_a_id, entity_b_id, relationship_type, weight,
                   cross_platform, sources, last_seen_at
            FROM entity_relationships
            WHERE (entity_a_id = $1::uuid OR entity_b_id = $1::uuid)
              AND ($2::boolean OR weight >= $3)
              AND ($4::text IS NULL OR relationship_type = $4)
              AND ($5::text IS NULL OR sources::text ILIKE ('%' || $5 || '%'))
            ORDER BY last_seen_at DESC NULLS LAST, weight DESC
            LIMIT 200
            """,
            entity_id,
            include_context_only,
            min_weight,
            relationship_type,
            source,
        )
    groups: dict[str, list[dict]] = {
        "shared_chats": [],
        "shared_locations": [],
        "face_coappearance": [],
        "username_domain_overlap": [],
        "interaction_edges": [],
        "recon_leads": [],
        "other": [],
    }
    for row in rows:
        item = _relationship_row(row)
        if confidence_bucket_filter and item["confidence_bucket"] != confidence_bucket_filter:
            continue
        rtype = row["relationship_type"] or ""
        if "chat" in rtype or "group" in rtype:
            groups["shared_chats"].append(item)
        elif "location" in rtype or "geo" in rtype:
            groups["shared_locations"].append(item)
        elif "face" in rtype:
            groups["face_coappearance"].append(item)
        elif "website" in rtype or "domain" in rtype or "username" in rtype or "bio" in rtype:
            groups["username_domain_overlap"].append(item)
        elif rtype == "interaction":
            groups["interaction_edges"].append(item)
        elif "recon" in rtype or (isinstance(row["sources"], dict) and row["sources"].get("source") == "spiderfoot"):
            groups["recon_leads"].append(item)
        else:
            groups["other"].append(item)
    return {"entity_id": entity_id, "groups": groups, "total": sum(len(v) for v in groups.values())}



from src.api.routes.graph_geo import (  # noqa: E402,F401
    _as_latlng_list,
    _caption_mentions_place,
    _decode_polyline,
    _downsample,
    _geo_event,
    _geo_events,
    _parse_latlng,
    entity_geo,
    entity_geo_quality,
    router as _graph_geo_router,
)
from src.api.routes.graph_chat import (  # noqa: E402,F401
    _conversation_thread_payload,
    chat_thread_detail,
    entity_associates,
    entity_chat_summary,
    entity_chat_threads,
    entity_network,
    entity_social_circle,
    router as _graph_chat_router,
)
from src.api.routes.graph_network import (  # noqa: E402,F401
    _decode_sources,
    _relationship_row,
    _relationship_why,
    get_interactions,
    get_relationships,
    graph_communities,
    graph_nodes_edges,
    graph_overview,
    graph_telegram_network,
    router as _graph_network_router,
)

router.include_router(_graph_geo_router)
router.include_router(_graph_chat_router)
router.include_router(_graph_network_router)
