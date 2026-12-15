"""Graph network routes split from graph.py (T05)."""

import logging
import re
from datetime import datetime

from fastapi import APIRouter, Query

from src.db.connection import get_analyzer_pool
from src.util.face_lookup import representative_faces, face_crop_url
from src.api.routes.uuid_validation import require_uuid
from src.merge_candidates import merge_candidate_min_weight
from src.pipeline.relationship_confidence import confidence_bucket

router = APIRouter(tags=["graph-part"])
logger = logging.getLogger(__name__)
_WORD_RE = re.compile(r"[A-Za-z]")


def _relationship_why(relationship_type: str, sources) -> str | None:
    if isinstance(sources, str):
        try:
            import json as _json
            sources = _json.loads(sources)
        except Exception:
            return None
    if not isinstance(sources, dict):
        return None

    explicit = sources.get("why")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()

    if relationship_type == "interaction":
        by_type = sources.get("by_type")
        if isinstance(by_type, dict) and by_type:
            pairs = sorted(by_type.items(), key=lambda item: (-int(item[1]), item[0]))
            return "Directed interactions: " + ", ".join(f"{k} {v}" for k, v in pairs[:4])
    if relationship_type == "social_graph_overlap":
        shared = sources.get("shared")
        jaccard = sources.get("jaccard")
        if shared is not None and jaccard is not None:
            return f"Shared-neighbour overlap: {shared} shared neighbours, jaccard {jaccard}."
    if relationship_type in {"telegram_group_co_member", "whatsapp_group_co_member"}:
        groups = sources.get("groups")
        if isinstance(groups, list) and groups:
            preview = ", ".join(str(g) for g in groups[:3])
            more = "" if len(groups) <= 3 else f" (+{len(groups) - 3} more)"
            return f"Shared group membership: {preview}{more}."
    if relationship_type == "temporal_hour_similarity":
        similarity = sources.get("similarity")
        if similarity is not None:
            return f"Hourly activity pattern similarity {similarity}."
    if relationship_type == "temporal_copost":
        events = sources.get("coincident_events")
        days = sources.get("copost_days")
        if events is not None and days is not None:
            return f"Repeated posting-time overlap: {events} close events across {days} days. Context only; not same-person evidence."
        return "Repeated posting-time overlap. Context only; not same-person evidence."
    if relationship_type == "same_person_probability":
        score = sources.get("score")
        signals = sources.get("contributing_signals")
        if score is not None and isinstance(signals, list):
            labels = [str(s.get("type")) for s in signals[:3] if isinstance(s, dict) and s.get("type")]
            return f"Same-person probability {score} from {', '.join(labels) or 'multiple signals'}."
    return None


def _decode_sources(sources):
    if isinstance(sources, str):
        try:
            import json as _json

            return _json.loads(sources)
        except Exception:
            return {}
    return sources if isinstance(sources, dict) else {}


def _relationship_row(row) -> dict:
    sources = _decode_sources(row["sources"])
    bucket = confidence_bucket(row["relationship_type"], row["weight"], bool(row["cross_platform"]))
    return {
        "id": str(row["id"]),
        "from_entity_id": str(row["entity_a_id"]) if row["entity_a_id"] else None,
        "to_entity_id": str(row["entity_b_id"]) if row["entity_b_id"] else None,
        "relationship_type": row["relationship_type"],
        "weight": row["weight"],
        "cross_platform": row["cross_platform"],
        "confidence_bucket": bucket,
        "source": "entity_relationships",
        "sources": sources,
        "why": _relationship_why(row["relationship_type"], sources),
        "last_seen_at": row["last_seen_at"].isoformat() if row["last_seen_at"] else None,
        "evidence_refs": sources.get("evidence_refs", []) if isinstance(sources, dict) else [],
    }



@router.get("/entities/{entity_id}/relationships")
async def get_relationships(entity_id: str):
    entity_id = require_uuid(entity_id)
    pool = get_analyzer_pool()
    min_merge_weight = merge_candidate_min_weight()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT r.id, r.entity_a_id, r.entity_b_id, r.relationship_type,
                   r.weight, r.sources, r.last_seen_at,
                   ea.canonical_name AS name_a, eb.canonical_name AS name_b
            FROM entity_relationships r
            LEFT JOIN entities ea ON r.entity_a_id = ea.id
            LEFT JOIN entities eb ON r.entity_b_id = eb.id
            WHERE (r.entity_a_id = $1::uuid OR r.entity_b_id = $1::uuid)
              AND (
                    r.relationship_type != 'same_person_probability'
                    OR COALESCE(
                        CASE WHEN jsonb_typeof(r.sources->'score') = 'number'
                             THEN (r.sources->>'score')::float8 * 100
                        END,
                        r.weight
                    ) >= $2
                  )
            ORDER BY r.weight DESC
        """, entity_id, min_merge_weight)

    return {
        "data": [
            {
                "id": str(r["id"]),
                "other_entity_id": str(r["entity_b_id"]) if str(r["entity_a_id"]) == entity_id else str(r["entity_a_id"]),
                "other_name": r["name_b"] if str(r["entity_a_id"]) == entity_id else r["name_a"],
                "relationship_type": r["relationship_type"],
                "weight": r["weight"],
                "sources": r["sources"],
                "why": _relationship_why(r["relationship_type"], r["sources"]),
            }
            for r in rows
        ]
    }


@router.get("/entities/{entity_id}/interactions")
async def get_interactions(
    entity_id: str,
    from_date: datetime | None = Query(None, alias="from"),
    to_date: datetime | None = Query(None, alias="to"),
):
    entity_id = require_uuid(entity_id)
    pool = get_analyzer_pool()
    params: list = [entity_id]
    conditions = []
    idx = 2
    if from_date:
        conditions.append(f"occurred_at >= ${idx}")
        params.append(from_date)
        idx += 1
    if to_date:
        conditions.append(f"occurred_at <= ${idx}")
        params.append(to_date)
        idx += 1
    where = ""
    if conditions:
        where = " AND " + " AND ".join(conditions)

    async with pool.acquire() as conn:
        rows = await conn.fetch(f"""
            WITH relevant AS (
                SELECT actor_entity_id, target_entity_id, interaction_type, occurred_at
                FROM entity_interactions
                WHERE actor_entity_id = $1::uuid {where}
                UNION ALL
                SELECT actor_entity_id, target_entity_id, interaction_type, occurred_at
                FROM entity_interactions
                WHERE target_entity_id = $1::uuid {where}
            )
            SELECT actor_entity_id::text AS actor_id,
                   target_entity_id::text AS target_id,
                   interaction_type,
                   COUNT(*)::int AS n,
                   MAX(occurred_at) AS last_ts
            FROM relevant
            GROUP BY actor_entity_id, target_entity_id, interaction_type
        """, *params)

        peers: dict[str, dict] = {}
        for row in rows:
            is_out = row["actor_id"] == entity_id
            peer_id = row["target_id"] if is_out else row["actor_id"]
            peer = peers.setdefault(peer_id, {
                "entity_id": peer_id,
                "out": {"total": 0, "by_type": {}, "last_ts": None},
                "in": {"total": 0, "by_type": {}, "last_ts": None},
                "last_ts": None,
            })
            bucket = peer["out"] if is_out else peer["in"]
            bucket["total"] += row["n"]
            bucket["by_type"][row["interaction_type"]] = row["n"]
            ts = row["last_ts"].isoformat() if row["last_ts"] else None
            if ts and (bucket["last_ts"] is None or ts > bucket["last_ts"]):
                bucket["last_ts"] = ts
            if ts and (peer["last_ts"] is None or ts > peer["last_ts"]):
                peer["last_ts"] = ts

        ids = list(peers)
        names = {}
        if ids:
            entity_rows = await conn.fetch(
                "SELECT id::text AS id, canonical_name FROM entities WHERE id = ANY($1::uuid[])",
                ids,
            )
            names = {row["id"]: row["canonical_name"] for row in entity_rows}
            rep = await representative_faces(conn, ids)
        else:
            rep = {}

    data = []
    for peer_id, payload in peers.items():
        payload["name"] = names.get(peer_id)
        payload["face"] = face_crop_url(rep.get(peer_id))
        payload["total"] = payload["out"]["total"] + payload["in"]["total"]
        data.append(payload)
    data.sort(key=lambda item: (-item["total"], item["name"] or item["entity_id"]))
    return {"data": data}


@router.get("/graph/overview")
async def graph_overview():
    pool = get_analyzer_pool()
    min_merge_weight = merge_candidate_min_weight()
    async with pool.acquire() as conn:
        stats = await conn.fetchrow("""
            SELECT COUNT(*) AS total_relationships,
                   COUNT(DISTINCT entity_a_id) + COUNT(DISTINCT entity_b_id) AS entities_in_graph,
                   COUNT(*) FILTER (WHERE relationship_type = 'whatsapp_group_co_member') AS whatsapp_co_members
            FROM entity_relationships
        """)
        type_counts = await conn.fetch("""
            SELECT relationship_type, COUNT(*)::int AS n
            FROM entity_relationships
            GROUP BY relationship_type
            ORDER BY n DESC, relationship_type
        """)

        top = await conn.fetch("""
            SELECT r.entity_a_id, r.entity_b_id, r.weight, r.relationship_type, r.sources,
                   ea.canonical_name AS name_a, eb.canonical_name AS name_b
            FROM entity_relationships r
            LEFT JOIN entities ea ON r.entity_a_id = ea.id
            LEFT JOIN entities eb ON r.entity_b_id = eb.id
            WHERE (
                    r.relationship_type != 'same_person_probability'
                    OR COALESCE(
                        CASE WHEN jsonb_typeof(r.sources->'score') = 'number'
                             THEN (r.sources->>'score')::float8 * 100
                        END,
                        r.weight
                    ) >= $1
                  )
            ORDER BY r.weight DESC LIMIT 20
        """, min_merge_weight)
        bridges = await conn.fetch("""
            SELECT bp.entity_id::text AS entity_id,
                   e.canonical_name,
                   COALESCE((bp.metadata->'graph_analytics'->>'betweenness')::double precision, 0) AS betweenness,
                   COALESCE((bp.metadata->'graph_analytics'->>'degree')::int, 0) AS degree,
                   COALESCE((bp.metadata->'graph_analytics'->>'strength')::int, 0) AS strength
            FROM behavioral_profiles bp
            JOIN entities e ON e.id = bp.entity_id
            WHERE bp.metadata->'graph_analytics' IS NOT NULL
            ORDER BY betweenness DESC, strength DESC, degree DESC
            LIMIT 20
        """)

    return {
        "total_relationships": stats["total_relationships"],
        "entities_in_graph": stats["entities_in_graph"],
        "whatsapp_co_members": stats["whatsapp_co_members"],
        "relationship_type_counts": {r["relationship_type"]: r["n"] for r in type_counts},
        "top_connections": [
            {
                "entity_a": {"id": str(r["entity_a_id"]), "name": r["name_a"]},
                "entity_b": {"id": str(r["entity_b_id"]), "name": r["name_b"]},
                "weight": r["weight"],
                "type": r["relationship_type"],
                "why": _relationship_why(r["relationship_type"], r["sources"]),
            }
            for r in top
        ],
        "top_bridges": [
            {
                "entity": {"id": r["entity_id"], "name": r["canonical_name"]},
                "betweenness": r["betweenness"],
                "degree": r["degree"],
                "strength": r["strength"],
            }
            for r in bridges
        ],
    }


@router.get("/graph/communities")
async def graph_communities():
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT bp.entity_id, bp.metadata->>'community_id' AS community_id,
                   e.canonical_name
            FROM behavioral_profiles bp
            JOIN entities e ON e.id = bp.entity_id
            WHERE bp.metadata->>'community_id' IS NOT NULL
        """)

    grouped: dict[str, list[dict]] = {}
    for r in rows:
        grouped.setdefault(r["community_id"], []).append({
            "entity_id": str(r["entity_id"]),
            "canonical_name": r["canonical_name"],
        })

    communities = [
        {
            "community_id": community_id,
            "member_count": len(members),
            "members": members,
        }
        for community_id, members in grouped.items()
        if len(members) >= 2
    ]
    communities.sort(key=lambda c: c["member_count"], reverse=True)

    return {"data": communities}


@router.get("/graph/nodes-edges")
async def graph_nodes_edges(
    limit: int = Query(300, ge=1, le=1000),
    min_weight: float = Query(0, ge=0),
    relationship_type: str | None = None,
    seed_entity_id: str | None = None,
):
    """Bounded nodes+edges for the client-side sigma.js/graphology WebGL renderer.

    Returns at most `limit` most-connected entities and the edges among them.
    If seed_entity_id is given, returns the ego-net (edges touching that entity).
    Always capped by `limit` so the JSON payload stays manageable.
    """
    from collections import Counter

    if seed_entity_id is not None:
        seed_entity_id = require_uuid(seed_entity_id)

    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        if seed_entity_id is not None:
            # Ego-net: all edges that touch the seed entity
            edge_rows = await conn.fetch(
                """
                SELECT entity_a_id::text AS src,
                       entity_b_id::text AS tgt,
                       weight,
                       relationship_type
                FROM entity_relationships
                WHERE (entity_a_id = $1::uuid OR entity_b_id = $1::uuid)
                  AND weight >= $2
                  AND ($3::text IS NULL OR relationship_type = $3)
                  AND entity_a_id IS NOT NULL
                  AND entity_b_id IS NOT NULL
                ORDER BY weight DESC
                LIMIT $4
                """,
                seed_entity_id,
                min_weight,
                relationship_type,
                limit * 3,
            )
        else:
            # Global: top edges by weight, then keep most-connected entities
            edge_rows = await conn.fetch(
                """
                SELECT entity_a_id::text AS src,
                       entity_b_id::text AS tgt,
                       weight,
                       relationship_type
                FROM entity_relationships
                WHERE weight >= $1
                  AND ($2::text IS NULL OR relationship_type = $2)
                  AND entity_a_id IS NOT NULL
                  AND entity_b_id IS NOT NULL
                ORDER BY weight DESC
                LIMIT $3
                """,
                min_weight,
                relationship_type,
                limit * 3,
            )

        degree: Counter[str] = Counter()
        raw_edges: list[tuple[str, str, float, str]] = []
        for r in edge_rows:
            src, tgt = r["src"], r["tgt"]
            raw_edges.append((src, tgt, float(r["weight"] or 0), r["relationship_type"] or ""))
            degree[src] += 1
            degree[tgt] += 1

        # Keep at most `limit` most-connected entities
        top_entities: set[str] = {eid for eid, _ in degree.most_common(limit)}

        # Filter edges to only those between kept entities
        filtered: list[tuple[str, str, float, str]] = [
            e for e in raw_edges if e[0] in top_entities and e[1] in top_entities
        ]

        # Final degree among filtered edges
        final_degree: Counter[str] = Counter()
        for src, tgt, _, _ in filtered:
            final_degree[src] += 1
            final_degree[tgt] += 1

        entity_ids = list({eid for src, tgt, _, _ in filtered for eid in (src, tgt)})
        if entity_ids:
            name_rows = await conn.fetch(
                "SELECT id::text AS id, canonical_name FROM entities WHERE id = ANY($1::uuid[])",
                entity_ids,
            )
            names: dict[str, str | None] = {r["id"]: r["canonical_name"] for r in name_rows}
        else:
            names = {}

    nodes = [
        {"id": eid, "label": names.get(eid) or eid[:8], "degree": final_degree[eid]}
        for eid in entity_ids
    ]
    edges = [
        {"source": src, "target": tgt, "weight": w, "type": rtype}
        for src, tgt, w, rtype in filtered
    ]
    return {"nodes": nodes, "edges": edges}


@router.get("/graph/telegram-network")
async def graph_telegram_network(
    limit: int = Query(300, ge=1, le=1000),
    min_weight: int = Query(1, ge=1),
    interaction_type: str | None = None,
):
    """Telegram chat-network graph: who-talks-to-whom.

    NODES = entities active on Telegram (distinct actor/target from entity_interactions
    WHERE source='telegram'), bounded to the top-`limit` most-connected entities.
    EDGES = directed, aggregated per (actor, target), summing per interaction_type.
    Returns stats with real totals from the bounded subset.
    """
    from collections import Counter

    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        # Pull all telegram interaction rows grouped by (actor, target, type)
        if interaction_type:
            edge_rows = await conn.fetch(
                """
                SELECT actor_entity_id::text AS src,
                       target_entity_id::text AS tgt,
                       interaction_type,
                       COUNT(*)::int AS n
                FROM entity_interactions
                WHERE source = 'telegram'
                  AND actor_entity_id IS NOT NULL
                  AND target_entity_id IS NOT NULL
                  AND interaction_type = $1
                GROUP BY actor_entity_id, target_entity_id, interaction_type
                """,
                interaction_type,
            )
        else:
            edge_rows = await conn.fetch(
                """
                SELECT actor_entity_id::text AS src,
                       target_entity_id::text AS tgt,
                       interaction_type,
                       COUNT(*)::int AS n
                FROM entity_interactions
                WHERE source = 'telegram'
                  AND actor_entity_id IS NOT NULL
                  AND target_entity_id IS NOT NULL
                GROUP BY actor_entity_id, target_entity_id, interaction_type
                """
            )

        # Accumulate degree (total interactions touching each entity)
        degree: Counter[str] = Counter()
        # Accumulate per-(src, tgt) type breakdown
        edge_map: dict[tuple[str, str], dict[str, int]] = {}
        for r in edge_rows:
            src, tgt = r["src"], r["tgt"]
            n = int(r["n"])
            degree[src] += n
            degree[tgt] += n
            key = (src, tgt)
            if key not in edge_map:
                edge_map[key] = {"replied": 0, "reacted": 0, "forwarded": 0, "total": 0}
            itype = r["interaction_type"] or "other"
            if itype in edge_map[key]:
                edge_map[key][itype] += n
            edge_map[key]["total"] += n

        # Keep top-`limit` most-connected entities by total interaction volume
        top_entities: set[str] = {eid for eid, _ in degree.most_common(limit)}

        # Filter edges: both endpoints in top set AND weight >= min_weight
        filtered_edges: list[tuple[str, str, dict[str, int]]] = [
            (src, tgt, data)
            for (src, tgt), data in edge_map.items()
            if src in top_entities and tgt in top_entities and data["total"] >= min_weight
        ]

        # Final degree = edge-count per node among filtered edges only
        final_degree: Counter[str] = Counter()
        for src, tgt, _ in filtered_edges:
            final_degree[src] += 1
            final_degree[tgt] += 1

        entity_ids = list({eid for src, tgt, _ in filtered_edges for eid in (src, tgt)})
        if entity_ids:
            name_rows = await conn.fetch(
                "SELECT id::text AS id, canonical_name FROM entities WHERE id = ANY($1::uuid[])",
                entity_ids,
            )
            names: dict[str, str | None] = {r["id"]: r["canonical_name"] for r in name_rows}
        else:
            names = {}

    total_replied = sum(d["replied"] for _, _, d in filtered_edges)
    total_reacted = sum(d["reacted"] for _, _, d in filtered_edges)
    total_forwarded = sum(d["forwarded"] for _, _, d in filtered_edges)

    nodes = [
        {"id": eid, "label": names.get(eid) or eid[:8], "degree": final_degree[eid]}
        for eid in entity_ids
    ]
    edges = [
        {
            "source": src,
            "target": tgt,
            "weight": data["total"],
            "types": {
                "replied": data["replied"],
                "reacted": data["reacted"],
                "forwarded": data["forwarded"],
            },
        }
        for src, tgt, data in filtered_edges
    ]
    return {
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "total_replied": total_replied,
            "total_reacted": total_reacted,
            "total_forwarded": total_forwarded,
        },
    }
