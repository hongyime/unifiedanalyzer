"""Graph chat/associates routes split from graph.py (T05)."""

import logging
import re

from fastapi import APIRouter, Query

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.util.face_lookup import representative_faces, face_crop_url
from src.api.routes.uuid_validation import require_uuid
from src.merge_candidates import merge_candidate_min_weight

router = APIRouter(tags=["graph-part"])

from src.api.routes.graph_network import _relationship_why  # noqa: E402,F401
logger = logging.getLogger(__name__)
_WORD_RE = re.compile(r"[A-Za-z]")


@router.get("/entities/{entity_id}/chat/summary")
async def entity_chat_summary(entity_id: str):
    entity_id = require_uuid(entity_id)
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT count(*)::int AS threads,
                   COALESCE(sum(message_count), 0)::int AS messages,
                   COALESCE(sum(reply_count), 0)::int AS replies,
                   COALESCE(sum(reaction_count), 0)::int AS reactions,
                   max(last_message_at) AS last_message_at
            FROM conversation_threads
            WHERE entity_id = $1::uuid OR peer_entity_id = $1::uuid
        """, entity_id)
    return {
        "entity_id": entity_id,
        "threads": row["threads"] if row else 0,
        "messages": row["messages"] if row else 0,
        "replies": row["replies"] if row else 0,
        "reactions": row["reactions"] if row else 0,
        "last_message_at": row["last_message_at"].isoformat() if row and row["last_message_at"] else None,
        "context_only": True,
    }


@router.get("/entities/{entity_id}/chat/threads")
async def entity_chat_threads(entity_id: str, limit: int = Query(25, ge=1, le=100)):
    entity_id = require_uuid(entity_id)
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        rows = await conn.fetch("""
            SELECT thread_id, source, entity_id::text, peer_entity_id::text,
                   title, started_at, last_message_at, message_count, reply_count,
                   reaction_count, forwarded_count, avg_response_seconds,
                   sentiment_summary, preview
            FROM conversation_threads
            WHERE entity_id = $1::uuid OR peer_entity_id = $1::uuid
            ORDER BY last_message_at DESC NULLS LAST
            LIMIT $2
        """, entity_id, limit)
    return {"entity_id": entity_id, "threads": [_conversation_thread_payload(r) for r in rows]}


@router.get("/chat/threads/{thread_id:path}")
async def chat_thread_detail(thread_id: str):
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        row = await conn.fetchrow("""
            SELECT thread_id, source, entity_id::text, peer_entity_id::text,
                   title, started_at, last_message_at, message_count, reply_count,
                   reaction_count, forwarded_count, avg_response_seconds,
                   sentiment_summary, preview
            FROM conversation_threads
            WHERE thread_id = $1
        """, thread_id)
        metrics = await conn.fetch("""
            SELECT cpm.entity_id::text, e.canonical_name, cpm.source,
                   cpm.message_count, cpm.reply_count, cpm.reaction_count,
                   cpm.avg_response_seconds, cpm.sentiment_summary
            FROM conversation_participant_metrics cpm
            LEFT JOIN entities e ON e.id = cpm.entity_id
            WHERE cpm.thread_id = $1
            ORDER BY cpm.message_count DESC
        """, thread_id)
    if not row:
        return {"thread": None, "participants": []}
    return {
        "thread": _conversation_thread_payload(row),
        "participants": [
            {
                "entity_id": r["entity_id"],
                "entity_name": r["canonical_name"],
                "source": r["source"],
                "message_count": r["message_count"],
                "reply_count": r["reply_count"],
                "reaction_count": r["reaction_count"],
                "avg_response_seconds": r["avg_response_seconds"],
                "sentiment_summary": r["sentiment_summary"] if isinstance(r["sentiment_summary"], dict) else {},
            }
            for r in metrics
        ],
    }


def _conversation_thread_payload(row) -> dict:
    return {
        "thread_id": row["thread_id"],
        "source": row["source"],
        "entity_id": row["entity_id"],
        "peer_entity_id": row["peer_entity_id"],
        "title": row["title"],
        "started_at": row["started_at"].isoformat() if row["started_at"] else None,
        "last_message_at": row["last_message_at"].isoformat() if row["last_message_at"] else None,
        "message_count": row["message_count"],
        "reply_count": row["reply_count"],
        "reaction_count": row["reaction_count"],
        "forwarded_count": row["forwarded_count"],
        "avg_response_seconds": row["avg_response_seconds"],
        "sentiment_summary": row["sentiment_summary"] if isinstance(row["sentiment_summary"], dict) else {},
        "preview": row["preview"] if isinstance(row["preview"], list) else [],
    }


@router.get("/entities/{entity_id}/associates")
async def entity_associates(entity_id: str, limit: int = Query(40, ge=1, le=100)):
    """"Seen with" co-presence from Instagram tagged photos
    (media_items kind='tagged'). content_id = tagged_<mediaPk>_<ownerPk> links a
    tagged person (entity_name) to the poster (ownerPk). For this entity the
    associates are: the posters who tagged them (entity is the tagged person) +
    the people they tagged (entity is the poster). Resolved to analyzer entities
    where possible; otherwise social_users supplies a name/photo."""
    entity_id = require_uuid(entity_id)
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        links = await conn.fetch(
            "SELECT platform_id, platform_username FROM entity_platform_links "
            "WHERE entity_id = $1::uuid AND source = 'instagram'", entity_id
        )
    try:
        collector = get_collector_pool()
    except Exception as e:  # noqa: BLE001 - associates are collector-sourced
        logger.warning("entity_associates collector read skipped: %s", e)
        return {"associates": [], "collector_skipped": True}
    ig_ids = [link["platform_id"] for link in links if link["platform_id"]]
    ig_users = [link["platform_username"] for link in links if link["platform_username"]]
    if not ig_ids and not ig_users:
        return {"associates": []}

    counts: dict = {}  # ("id", ownerPk) | ("user", username) -> shared media count
    async with collector.acquire() as cc:
        if ig_users:
            rowsA = await cc.fetch("""
                SELECT split_part(content_id,'_',3) AS owner,
                       count(DISTINCT split_part(content_id,'_',2)) AS shared
                FROM media_items
                WHERE source='instagram' AND kind='tagged'
                  AND entity_name = ANY($1::text[]) AND split_part(content_id,'_',3) <> ''
                GROUP BY 1
            """, ig_users)
            for r in rowsA:
                counts[("id", r["owner"])] = counts.get(("id", r["owner"]), 0) + r["shared"]
        if ig_ids:
            rowsB = await cc.fetch("""
                SELECT entity_name AS tagged,
                       count(DISTINCT split_part(content_id,'_',2)) AS shared
                FROM media_items
                WHERE source='instagram' AND kind='tagged'
                  AND split_part(content_id,'_',3) = ANY($1::text[]) AND entity_name IS NOT NULL
                GROUP BY 1
            """, ig_ids)
            for r in rowsB:
                counts[("user", r["tagged"])] = counts.get(("user", r["tagged"]), 0) + r["shared"]

        owner_ids = [k[1] for k in counts if k[0] == "id"]
        direct_users = [k[1] for k in counts if k[0] == "user"]
        su_by_id: dict = {}
        su_by_user: dict = {}
        if owner_ids:
            rows = await cc.fetch(
                "SELECT platform_user_id, username, display_name, profile_photo_url "
                "FROM social_users WHERE platform='instagram' AND platform_user_id = ANY($1::text[])", owner_ids)
            su_by_id = {r["platform_user_id"]: r for r in rows}
        if direct_users:
            rows = await cc.fetch(
                "SELECT username, display_name, profile_photo_url "
                "FROM social_users WHERE platform='instagram' AND username = ANY($1::text[])", direct_users)
            su_by_user = {r["username"]: r for r in rows}

    # collapse to per-username associates
    assoc: dict = {}
    for (kind, val), shared in counts.items():
        if kind == "id":
            su = su_by_id.get(val)
            if not su or not su["username"]:
                continue  # unresolvable owner id
            uname, display, photo = su["username"], su["display_name"], su["profile_photo_url"]
        else:
            uname = val
            su = su_by_user.get(val)
            display = su["display_name"] if su else None
            photo = su["profile_photo_url"] if su else None
        a = assoc.setdefault(uname, {"username": uname, "display": display, "photo": photo, "shared": 0})
        a["shared"] += shared
        a["display"] = a["display"] or display
        a["photo"] = a["photo"] or photo

    unames = list(assoc)
    ent_map: dict = {}
    rep: dict = {}
    if unames:
        async with analyzer.acquire() as conn:
            erows = await conn.fetch("""
                SELECT lower(platform_username) AS u, entity_id::text AS eid,
                       (SELECT canonical_name FROM entities e WHERE e.id = epl.entity_id) AS name
                FROM entity_platform_links epl
                WHERE source = 'instagram' AND lower(platform_username) = ANY($1::text[])
            """, [u.lower() for u in unames])
            ent_map = {r["u"]: (r["eid"], r["name"]) for r in erows}
            rep = await representative_faces(conn, [v[0] for v in ent_map.values()])

    out = []
    for a in sorted(assoc.values(), key=lambda x: -x["shared"]):
        eid, ename = ent_map.get(a["username"].lower(), (None, None))
        out.append({
            "username": a["username"], "full_name": ename or a["display"], "shared": a["shared"],
            "entity_id": eid, "entity_name": ename,
            "face": face_crop_url(rep.get(eid)) if eid else a["photo"],
        })
    return {"associates": out[:limit]}


@router.get("/entities/{entity_id}/social-circle")
async def entity_social_circle(entity_id: str, limit: int = Query(80, ge=1, le=200)):
    """Face associations from this entity's own media.

    `face_associations` stores the other detected faces in photos/videos owned by
    the entity. The frontend expects both unmatched face leads and matched known
    people, so this keeps every association and resolves a best entity match only
    when the associated face is already bridged through public.entity_faces.
    """
    entity_id = require_uuid(entity_id)
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT fa.associated_face_id,
                   fa.media_item_id,
                   fa.quality_score,
                   fa.first_seen_at,
                   match.entity_id::text AS matched_entity_id,
                   match.canonical_name AS matched_entity_name,
                   match.confidence AS matched_confidence
            FROM face_associations fa
            LEFT JOIN LATERAL (
                SELECT ef.entity_id,
                       e.canonical_name,
                       ef.confidence
                FROM public.entity_faces ef
                JOIN entities e ON e.id = ef.entity_id
                WHERE ef.face_id = fa.associated_face_id
                  AND ef.entity_id <> fa.entity_id
                ORDER BY ef.confidence DESC NULLS LAST, e.canonical_name NULLS LAST
                LIMIT 1
            ) AS match ON TRUE
            WHERE fa.entity_id = $1::uuid
            ORDER BY
                match.confidence DESC NULLS LAST,
                fa.quality_score DESC NULLS LAST,
                fa.first_seen_at DESC NULLS LAST
            LIMIT $2
        """, entity_id, limit)

    return {
        "associations": [
            {
                "associated_face_id": r["associated_face_id"],
                "face_crop_url": face_crop_url(r["associated_face_id"]),
                "media_item_id": r["media_item_id"],
                "matched_entity_id": r["matched_entity_id"],
                "matched_entity_name": r["matched_entity_name"],
                "matched_confidence": r["matched_confidence"],
                "first_seen_at": r["first_seen_at"].isoformat() if r["first_seen_at"] else None,
            }
            for r in rows
        ]
    }


@router.get("/entities/{entity_id}/network")
async def entity_network(entity_id: str, limit: int = Query(30, ge=1, le=80)):
    """Ego-graph: the entity + its strongest neighbours (edges from
    entity_relationships, any type), each with a face. The client lays this out
    radially; clicking a neighbour recenters the investigation."""
    entity_id = require_uuid(entity_id)
    pool = get_analyzer_pool()
    min_merge_weight = merge_candidate_min_weight()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT r.relationship_type, r.entity_a_id, r.entity_b_id, r.weight, r.sources,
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
                    ) >= $3
                  )
            ORDER BY r.weight DESC
            LIMIT $2
        """, entity_id, limit, min_merge_weight)

        neighbors: dict[str, dict] = {}
        for r in rows:
            if str(r["entity_a_id"]) == entity_id:
                oid, oname = str(r["entity_b_id"]), r["name_b"]
            else:
                oid, oname = str(r["entity_a_id"]), r["name_a"]
            n = neighbors.setdefault(oid, {"id": oid, "name": oname, "weight": 0, "types": set(), "why": None})
            n["weight"] = max(n["weight"], r["weight"] or 0)
            n["types"].add(r["relationship_type"])
            why = _relationship_why(r["relationship_type"], r["sources"])
            if why and (n["why"] is None or (r["weight"] or 0) >= n["weight"]):
                n["why"] = why

        rep = await representative_faces(conn, list(neighbors) + [entity_id])
        center_name = await conn.fetchval("SELECT canonical_name FROM entities WHERE id=$1::uuid", entity_id)

    return {
        "center": {"id": entity_id, "name": center_name, "face": face_crop_url(rep.get(entity_id))},
        "nodes": [
            {"id": n["id"], "name": n["name"], "weight": n["weight"],
             "types": sorted(n["types"]), "face": face_crop_url(rep.get(n["id"])), "why": n["why"]}
            for n in sorted(neighbors.values(), key=lambda x: -x["weight"])
        ],
    }


