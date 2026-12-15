"""Face-to-entity bridging split from face_clustering.py (T05)."""

import asyncio
import logging
import os
from uuid import UUID

import numpy as np

from asyncpg.exceptions import QueryCanceledError

from src.db.connection import get_analyzer_pool, get_collector_pool, is_collector_unavailable_error
from src.pipeline.face_clustering import (
    _DERIVED_PROPAGATION_METHODS,
    _DRIVE_XREF_BATCH,
    _DRIVE_XREF_EXACT_PAIR_MAX,
    _DRIVE_XREF_THRESHOLD,
    _DRIVE_XREF_TOP_MARGIN,
    _FACE_EXACT_SEARCH_MAX,
    _FACE_FAISS_THREADS,
    _FACE_HNSW_EF_CONSTRUCTION,
    _FACE_HNSW_EF_SEARCH,
    _FACE_HNSW_M,
    _FACE_KNN_PROPAGATION_BATCH,
    _FACE_KNN_PROPAGATION_THRESHOLD,
    _FACE_MEDIA_ATTRIBUTION_MAX_FACES,
    _UNKNOWN_FACE_COUNT,
    _ensure_schema,
    _normalized_matrix,
)

logger = logging.getLogger(__name__)

async def propagate_drive_faces_via_knn() -> dict:
    """Axis-3 Change-2: bridge orphan drive faces to entities via direct FAISS
    kNN against bridged collector-face anchors, WITHOUT requiring cluster
    co-membership.

    The cluster-based drive_cross_ref path (in propagate_entity_faces) is
    starved: a drive face only gets attributed when it co-clusters with a
    bridged collector face, which rarely happens across independent scans of
    the drive corpus. This path fires kNN directly against the anchor set, so
    an orphan drive face wins attribution whenever a clear single-entity
    match exists in embedding space.

    Guarded by:
      - top-1 cosine >= _DRIVE_XREF_THRESHOLD (default 0.55)
      - top-1 entity matches top-2 entity, OR top-2 cosine < top-1 - margin
        (default 0.05) — a "clear winner" gate that rejects ambiguous kNN
        neighborhoods (e.g. two entities with faces equally close).

    Confidence is attenuated (top-1 cosine * 0.7) because this is an INDIRECT
    attribution (no platform-owner link on the source image, no co-cluster
    corroboration). Idempotent via ON CONFLICT DO NOTHING on entity_faces.

    Uses FAISS if available; if the import fails we log and return a skipped
    stats row so the phase never hard-fails on a missing optional dep."""
    import time
    _t = time.monotonic()
    stats = {"drive_faces_scanned": 0, "linked": 0, "clear_winner_skipped": 0,
             "below_threshold_skipped": 0, "no_anchors": 0}
    try:
        import faiss  # noqa: F401
    except ImportError:
        logger.warning("faiss unavailable; skipping drive_face_xref")
        return {"skipped": "faiss_unavailable"}

    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        # Bridged anchors: every face already linked to an entity, in embedding
        # space. This is the "known people" corpus we kNN against.
        anchor_rows = await conn.fetch("""
            WITH contested_clusters AS (
                SELECT f.cluster_id
                FROM facetracker.faces f
                JOIN public.entity_faces ef ON ef.face_id = f.id
                WHERE f.cluster_id IS NOT NULL
                  AND NOT COALESCE(f.is_junk, FALSE)
                GROUP BY f.cluster_id
                HAVING count(DISTINCT ef.entity_id) > 1
            )
            SELECT ef.entity_id::text AS entity_id, f.id AS face_id,
                   f.embedding_vec::text AS emb
            FROM public.entity_faces ef
            JOIN facetracker.faces f ON f.id = ef.face_id
            WHERE f.embedding_vec IS NOT NULL
              AND NOT COALESCE(f.is_junk, FALSE)
              AND (
                    f.cluster_id IS NULL
                    OR NOT EXISTS (
                        SELECT 1
                        FROM contested_clusters cc
                        WHERE cc.cluster_id = f.cluster_id
                    )
                  )
        """)
        if not anchor_rows:
            stats["no_anchors"] = 1
            return stats

        # Orphan drive faces: no entity_faces row yet. Bounded per pass so a
        # huge orphan pool doesn't monopolise a cycle; the next pass picks up
        # where this one left off (idempotent inserts).
        drive_rows = await conn.fetch("""
            WITH cluster_entity_counts AS (
                SELECT f.cluster_id, count(DISTINCT ef.entity_id) AS entity_count
                FROM facetracker.faces f
                JOIN public.entity_faces ef ON ef.face_id = f.id
                WHERE f.cluster_id IS NOT NULL
                  AND NOT COALESCE(f.is_junk, FALSE)
                GROUP BY f.cluster_id
            )
            SELECT f.id AS face_id, f.embedding_vec::text AS emb
            FROM facetracker.faces f
            JOIN facetracker.images i ON i.id = f.image_id
            LEFT JOIN public.entity_faces ef ON ef.face_id = f.id
            LEFT JOIN cluster_entity_counts target_cec
              ON target_cec.cluster_id = f.cluster_id
            WHERE ef.face_id IS NULL AND f.embedding_vec IS NOT NULL
              AND NOT COALESCE(f.is_junk, FALSE)
              AND i.file_path LIKE '/mnt/%'
              AND i.file_hash !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              AND COALESCE(target_cec.entity_count, 0) = 0
            LIMIT $1
        """, _DRIVE_XREF_BATCH)

    stats["drive_faces_scanned"] = len(drive_rows)
    if not drive_rows:
        return stats

    # Build the in-memory FAISS index over anchor embeddings. L2-normalize both
    # sides so inner-product == cosine similarity. This is CPU-heavy on full
    # runs (thousands of drive faces x thousands of anchors), so keep the whole
    # parse/index/search block off the event loop and use HNSW for large anchor
    # corpora. Exact flat search is still used for small deterministic batches.
    anchor_entity_ids = [r["entity_id"] for r in anchor_rows]
    k = min(5, len(anchor_entity_ids))

    def _search():
        A = _normalized_matrix([r["emb"] for r in anchor_rows])
        D = _normalized_matrix([r["emb"] for r in drive_rows])
        if A is None or D is None:
            return None, None
        import faiss
        if _FACE_FAISS_THREADS > 0 and hasattr(faiss, "omp_set_num_threads"):
            faiss.omp_set_num_threads(_FACE_FAISS_THREADS)
        pair_count = len(A) * len(D)
        if len(A) <= _FACE_EXACT_SEARCH_MAX and pair_count <= _DRIVE_XREF_EXACT_PAIR_MAX:
            logger.info(
                "drive_face_xref: using exact FAISS search "
                "(anchors=%d, drive=%d, pairs=%d)",
                len(A), len(D), pair_count,
            )
            index = faiss.IndexFlatIP(A.shape[1])
        else:
            logger.info(
                "drive_face_xref: using FAISS HNSW search "
                "(anchors=%d, drive=%d, pairs=%d, exact_limit=%d, pair_limit=%d, m=%d, ef_search=%d)",
                len(A), len(D), pair_count, _FACE_EXACT_SEARCH_MAX, _DRIVE_XREF_EXACT_PAIR_MAX,
                _FACE_HNSW_M, _FACE_HNSW_EF_SEARCH,
            )
            index = faiss.IndexHNSWFlat(A.shape[1], _FACE_HNSW_M, faiss.METRIC_INNER_PRODUCT)
            index.hnsw.efConstruction = _FACE_HNSW_EF_CONSTRUCTION
            index.hnsw.efSearch = _FACE_HNSW_EF_SEARCH
        index.add(np.ascontiguousarray(A, dtype=np.float32))
        return index.search(np.ascontiguousarray(D, dtype=np.float32), k)

    try:
        sims, idxs = await asyncio.to_thread(_search)
    except Exception:
        logger.warning("drive_face_xref FAISS search failed; skipping phase", exc_info=True)
        return {**stats, "skipped": "faiss_search_failed"}
    if sims is None or idxs is None:
        return stats

    new_links: list[tuple] = []
    for i, row in enumerate(drive_rows):
        top1_sim = float(sims[i, 0])
        if top1_sim < _DRIVE_XREF_THRESHOLD:
            stats["below_threshold_skipped"] += 1
            continue
        top1_entity = anchor_entity_ids[int(idxs[i, 0])]
        # Clear-winner test: prefer top-1 iff its entity matches top-2's entity
        # OR top-2 cosine is at least _DRIVE_XREF_TOP_MARGIN below top-1. This
        # rejects genuine kNN ambiguity (two different entities equally close).
        if k >= 2:
            top2_sim = float(sims[i, 1])
            top2_entity = anchor_entity_ids[int(idxs[i, 1])]
            if top1_entity != top2_entity and top2_sim >= top1_sim - _DRIVE_XREF_TOP_MARGIN:
                stats["clear_winner_skipped"] += 1
                continue
        confidence = top1_sim * 0.7  # attenuate: indirect attribution
        new_links.append((top1_entity, int(row["face_id"]), None,
                          float(confidence), "drive_cross_ref_knn"))

    if new_links:
        async with analyzer.acquire() as conn:
            await conn.executemany("""
                INSERT INTO public.entity_faces
                    (entity_id, face_id, media_item_id, confidence, method)
                VALUES ($1::uuid, $2, $3, $4, $5)
                ON CONFLICT (entity_id, face_id) DO NOTHING
            """, new_links)
        stats["linked"] = len(new_links)
        # Two drive faces in one cluster can win different entities here, and
        # this runs after the clustering-time unsafe purge, so re-apply the
        # gate: derived links in clusters that now map to >1 entity go. Left
        # alone they tripped readiness face_identity_safety (2026-12-06).
        purge = await purge_unsafe_entity_face_links()
        stats["post_link_purge"] = purge

    stats["wall_s"] = round(time.monotonic() - _t, 1)
    logger.info("Drive-face kNN xref: %s", stats)
    return stats



def _uuid_media_ids(media_ids: list[str]) -> list[str]:
    out: list[str] = []
    for media_id in media_ids:
        try:
            out.append(str(UUID(str(media_id))))
        except (TypeError, ValueError):
            continue
    return out


def _chunks(items: list[str], size: int = 5000):
    for i in range(0, len(items), size):
        yield items[i:i + size]


async def _build_entity_lookup(conn) -> dict[tuple[str, str], str]:
    rows = await conn.fetch("""
        SELECT entity_id::text AS eid, source, platform_id, platform_username
        FROM entity_platform_links
        WHERE retracted_at IS NULL
    """)
    lookup: dict[tuple[str, str], str] = {}
    for row in rows:
        source = str(row["source"] or "").lower()
        for value in (row["platform_id"], row["platform_username"]):
            if not value:
                continue
            text = str(value)
            lookup[(source, text)] = row["eid"]
            lookup[(source, text.lower())] = row["eid"]
    return lookup


def _resolve_owner_entity(
    lookup: dict[tuple[str, str], str],
    source: str | None,
    owner: str | None,
) -> str | None:
    if not source or not owner:
        return None
    src = source.lower()
    return lookup.get((src, owner)) or lookup.get((src, owner.lower()))


async def _fetch_indexed_media_ids(*, only_unbridged: bool, max_faces: int | None = None) -> list[str]:
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        await _ensure_schema(conn)
        rows = await conn.fetch("""
            SELECT DISTINCT i.file_hash AS media_item_id
            FROM facetracker.images i
            JOIN facetracker.faces f ON f.image_id = i.id
            WHERE i.file_hash ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              AND f.embedding_vec IS NOT NULL
              AND NOT COALESCE(f.is_junk, FALSE)
              AND ($1::int IS NULL OR $1 <= 0 OR COALESCE(i.face_count, $2) <= $1)
              AND (
                    NOT $3::bool
                    OR NOT EXISTS (SELECT 1 FROM public.entity_faces ef WHERE ef.face_id = f.id)
                  )
        """, max_faces, _UNKNOWN_FACE_COUNT, only_unbridged)
    return [r["media_item_id"] for r in rows if r["media_item_id"]]


async def _fetch_collector_media_owners(media_ids: list[str], *, profile_only: bool) -> list[dict]:
    uuid_ids = _uuid_media_ids(media_ids)
    if not uuid_ids:
        return []

    collector = get_collector_pool()
    rows: list[dict] = []
    profile_content_types = ["profile_photo", "avatar", "profile_pic"]
    profile_kinds = ["profile", "profile_photo", "avatar"]
    async with collector.acquire() as conn:
        for chunk in _chunks(uuid_ids):
            if profile_only:
                records = await conn.fetch("""
                    SELECT id::text AS media_item_id, source, entity_id, content_type, kind
                    FROM media_items
                    WHERE id = ANY($1::uuid[])
                      AND NULLIF(entity_id, '') IS NOT NULL
                      AND (
                            content_type = ANY($2::text[])
                            OR kind = ANY($3::text[])
                          )
                """, chunk, profile_content_types, profile_kinds)
            else:
                records = await conn.fetch("""
                    SELECT id::text AS media_item_id, source, entity_id, content_type, kind
                    FROM media_items
                    WHERE id = ANY($1::uuid[])
                      AND NULLIF(entity_id, '') IS NOT NULL
                """, chunk)
            rows.extend(dict(r) for r in records)
    return rows


async def _upsert_media_owner_face_links(
    owner_rows: list[dict],
    *,
    method: str,
    confidence: float,
    update_existing: bool,
    max_faces: int,
) -> dict:
    if not owner_rows:
        return {"media_resolved": 0, "linked": 0, "updated": 0}

    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        lookup = await _build_entity_lookup(conn)
        records_by_media: dict[str, tuple[str, str, float]] = {}
        for row in owner_rows:
            entity_id = _resolve_owner_entity(
                lookup,
                row.get("source"),
                row.get("entity_id"),
            )
            if entity_id:
                records_by_media[str(row["media_item_id"])] = (
                    str(row["media_item_id"]),
                    entity_id,
                    confidence,
                )
        records = list(records_by_media.values())
        if not records:
            return {"media_resolved": 0, "linked": 0, "updated": 0}

        async with conn.transaction():
            await conn.execute("""
                CREATE TEMP TABLE tmp_face_media_owners (
                    media_item_id TEXT PRIMARY KEY,
                    entity_id     TEXT NOT NULL,
                    confidence    FLOAT8 NOT NULL
                ) ON COMMIT DROP
            """)
            await conn.copy_records_to_table(
                "tmp_face_media_owners",
                records=records,
                columns=["media_item_id", "entity_id", "confidence"],
            )

            updated = 0
            if update_existing:
                updated = await conn.fetchval("""
                    WITH candidates AS (
                        SELECT DISTINCT
                               t.entity_id::uuid AS entity_id,
                               f.id              AS face_id,
                               t.media_item_id,
                               t.confidence
                        FROM tmp_face_media_owners t
                        JOIN facetracker.images i ON i.file_hash = t.media_item_id
                        JOIN facetracker.faces f ON f.image_id = i.id
                        WHERE f.embedding_vec IS NOT NULL
                          AND NOT COALESCE(f.is_junk, FALSE)
                          AND COALESCE(i.face_count, $2) <= $3
                    ),
                    changed AS (
                        UPDATE public.entity_faces ef
                        SET method = $1,
                            confidence = GREATEST(COALESCE(ef.confidence, 0), c.confidence),
                            media_item_id = COALESCE(ef.media_item_id, c.media_item_id)
                        FROM candidates c
                        WHERE ef.entity_id = c.entity_id
                          AND ef.face_id = c.face_id
                          AND (
                                ef.method IS DISTINCT FROM $1
                                OR COALESCE(ef.confidence, 0) < c.confidence
                              )
                        RETURNING 1
                    )
                    SELECT count(*) FROM changed
                """, method, _UNKNOWN_FACE_COUNT, max_faces) or 0

            linked = await conn.fetchval("""
                WITH candidates AS (
                    SELECT DISTINCT
                           t.entity_id::uuid AS entity_id,
                           f.id              AS face_id,
                           t.media_item_id,
                           t.confidence
                    FROM tmp_face_media_owners t
                    JOIN facetracker.images i ON i.file_hash = t.media_item_id
                    JOIN facetracker.faces f ON f.image_id = i.id
                    WHERE f.embedding_vec IS NOT NULL
                      AND NOT COALESCE(f.is_junk, FALSE)
                      AND COALESCE(i.face_count, $2) <= $3
                      AND NOT EXISTS (
                          SELECT 1 FROM public.entity_faces existing
                          WHERE existing.face_id = f.id
                      )
                ),
                inserted AS (
                    INSERT INTO public.entity_faces
                        (entity_id, face_id, media_item_id, confidence, method)
                    SELECT entity_id, face_id, media_item_id, confidence, $1
                    FROM candidates
                    ON CONFLICT (entity_id, face_id) DO NOTHING
                    RETURNING 1
                )
                SELECT count(*) FROM inserted
            """, method, _UNKNOWN_FACE_COUNT, max_faces) or 0

    return {
        "media_resolved": len(records),
        "linked": int(linked),
        "updated": int(updated),
        "max_faces_per_media": max_faces,
    }


async def bridge_faces_by_cluster_propagation() -> dict:
    """Propagate a single, uncontested entity label across each face cluster.

    This is intentionally broader than the older group-photo-guarded
    propagate_entity_faces(): once clustering has put faces in the same person
    component, any cluster with exactly one bridged entity becomes an attribution
    source for every still-unbridged non-junk face in that cluster. Clusters
    already containing >1 bridged entity are left untouched and counted.
    """
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        await _ensure_schema(conn)
        row = await conn.fetchrow("""
            WITH cluster_entities AS (
                SELECT f.cluster_id,
                       count(DISTINCT ef.entity_id) AS entity_count,
                       min(ef.entity_id::text)      AS entity_id
                FROM facetracker.faces f
                JOIN public.entity_faces ef ON ef.face_id = f.id
                WHERE f.cluster_id IS NOT NULL
                  AND NOT COALESCE(f.is_junk, FALSE)
                GROUP BY f.cluster_id
            ),
            eligible AS (
                SELECT cluster_id, entity_id
                FROM cluster_entities
                WHERE entity_count = 1
            ),
            contested AS (
                SELECT cluster_id
                FROM cluster_entities
                WHERE entity_count > 1
            ),
            dominant AS (
                UPDATE facetracker.face_clusters fc
                SET dominant_entity_id = e.entity_id::uuid
                FROM eligible e
                WHERE fc.cluster_id = e.cluster_id
                RETURNING fc.cluster_id
            ),
            candidates AS (
                SELECT DISTINCT
                       e.entity_id::uuid AS entity_id,
                       f.id              AS face_id,
                       CASE
                         WHEN i.file_hash ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                         THEN i.file_hash
                         ELSE NULL
                       END AS media_item_id
                FROM eligible e
                JOIN facetracker.faces f ON f.cluster_id = e.cluster_id
                JOIN facetracker.images i ON i.id = f.image_id
                WHERE f.embedding_vec IS NOT NULL
                  AND NOT COALESCE(f.is_junk, FALSE)
                  AND NOT EXISTS (
                      SELECT 1 FROM public.entity_faces existing
                      WHERE existing.face_id = f.id
                  )
            ),
            inserted AS (
                INSERT INTO public.entity_faces
                    (entity_id, face_id, media_item_id, confidence, method)
                SELECT entity_id, face_id, media_item_id, 0.90, 'cluster_propagation'
                FROM candidates
                ON CONFLICT (entity_id, face_id) DO NOTHING
                RETURNING 1
            )
            SELECT
                (SELECT count(*) FROM eligible)   AS clusters_with_single_entity,
                (SELECT count(*) FROM contested)  AS contested_clusters,
                (SELECT count(*) FROM candidates) AS candidate_faces,
                (SELECT count(*) FROM inserted)   AS linked
        """)
    stats = dict(row)
    logger.info("face bridge cluster_propagation: %s", stats)
    return stats


async def bridge_profile_photo_faces() -> dict:
    try:
        media_ids = await _fetch_indexed_media_ids(
            only_unbridged=False,
            max_faces=_FACE_MEDIA_ATTRIBUTION_MAX_FACES,
        )
        owner_rows = await _fetch_collector_media_owners(media_ids, profile_only=True)
    except Exception as exc:  # noqa: BLE001 - collector owner context is optional
        if is_collector_unavailable_error(exc):
            logger.warning("face bridge profile_photo skipped: collector unavailable (%s)", exc)
            return {"collector_skipped": True, "linked": 0, "updated": 0}
        raise

    stats = await _upsert_media_owner_face_links(
        owner_rows,
        method="profile_photo",
        confidence=0.95,
        update_existing=True,
        max_faces=_FACE_MEDIA_ATTRIBUTION_MAX_FACES,
    )
    stats["media_candidates"] = len(media_ids)
    stats["collector_rows"] = len(owner_rows)
    logger.info("face bridge profile_photo: %s", stats)
    return stats


async def bridge_media_owner_faces() -> dict:
    try:
        media_ids = await _fetch_indexed_media_ids(
            only_unbridged=True,
            max_faces=_FACE_MEDIA_ATTRIBUTION_MAX_FACES,
        )
        owner_rows = await _fetch_collector_media_owners(media_ids, profile_only=False)
    except Exception as exc:  # noqa: BLE001 - collector owner context is optional
        if is_collector_unavailable_error(exc):
            logger.warning("face bridge media_attribution skipped: collector unavailable (%s)", exc)
            return {"collector_skipped": True, "linked": 0, "updated": 0}
        raise

    stats = await _upsert_media_owner_face_links(
        owner_rows,
        method="media_attribution",
        confidence=0.65,
        update_existing=False,
        max_faces=_FACE_MEDIA_ATTRIBUTION_MAX_FACES,
    )
    stats["media_candidates"] = len(media_ids)
    stats["collector_rows"] = len(owner_rows)
    stats["max_faces_per_media"] = _FACE_MEDIA_ATTRIBUTION_MAX_FACES
    logger.info("face bridge media_attribution: %s", stats)
    return stats


async def bridge_faces_via_knn_propagation() -> dict:
    analyzer = get_analyzer_pool()
    stats = {
        "threshold": _FACE_KNN_PROPAGATION_THRESHOLD,
        "faces_scanned": 0,
        "linked": 0,
        "no_anchors": 0,
    }
    async with analyzer.acquire() as conn:
        await _ensure_schema(conn)
        anchor_count = await conn.fetchval("""
            SELECT count(*)
            FROM public.entity_faces ef
            JOIN facetracker.faces f ON f.id = ef.face_id
            WHERE f.embedding_vec IS NOT NULL
              AND NOT COALESCE(f.is_junk, FALSE)
        """) or 0
        if anchor_count == 0:
            stats["no_anchors"] = 1
            return stats

        async with conn.transaction():
            await conn.execute("SET LOCAL enable_seqscan = off")
            await conn.execute("SET LOCAL ivfflat.probes = 10")
            row = await conn.fetchrow("""
                WITH cluster_entity_counts AS (
                    SELECT f.cluster_id, count(DISTINCT ef.entity_id) AS entity_count
                    FROM facetracker.faces f
                    JOIN public.entity_faces ef ON ef.face_id = f.id
                    WHERE f.cluster_id IS NOT NULL
                      AND NOT COALESCE(f.is_junk, FALSE)
                    GROUP BY f.cluster_id
                ),
                targets AS (
                    SELECT f.id AS face_id,
                           f.embedding_vec,
                           CASE
                             WHEN i.file_hash ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                             THEN i.file_hash
                             ELSE NULL
                           END AS media_item_id
                    FROM facetracker.faces f
                    JOIN facetracker.images i ON i.id = f.image_id
                    LEFT JOIN cluster_entity_counts target_cec
                      ON target_cec.cluster_id = f.cluster_id
                    WHERE f.embedding_vec IS NOT NULL
                      AND NOT COALESCE(f.is_junk, FALSE)
                      -- KNN only seeds clusters with no bridged entity yet.
                      -- Clusters with one entity are handled by cluster_propagation;
                      -- clusters with multiple entities are contested and unsafe.
                      AND COALESCE(target_cec.entity_count, 0) = 0
                      AND NOT EXISTS (
                          SELECT 1 FROM public.entity_faces existing
                          WHERE existing.face_id = f.id
                      )
                    ORDER BY f.quality_score DESC NULLS LAST
                    LIMIT $2
                ),
                nearest AS (
                    SELECT t.face_id,
                           t.media_item_id,
                           nn.entity_id,
                           nn.similarity
                    FROM targets t
                    CROSS JOIN LATERAL (
                        SELECT ef.entity_id,
                               1 - (anchor.embedding_vec <=> t.embedding_vec) AS similarity
                        FROM public.entity_faces ef
                        JOIN facetracker.faces anchor ON anchor.id = ef.face_id
                        LEFT JOIN cluster_entity_counts anchor_cec
                          ON anchor_cec.cluster_id = anchor.cluster_id
                        WHERE anchor.embedding_vec IS NOT NULL
                          AND NOT COALESCE(anchor.is_junk, FALSE)
                          -- Do not propagate from ambiguous identity neighborhoods.
                          AND (anchor.cluster_id IS NULL OR anchor_cec.entity_count = 1)
                        ORDER BY anchor.embedding_vec <=> t.embedding_vec
                        LIMIT 1
                    ) nn
                    WHERE nn.similarity >= $1
                ),
                inserted AS (
                    INSERT INTO public.entity_faces
                        (entity_id, face_id, media_item_id, confidence, method)
                    SELECT entity_id, face_id, media_item_id, similarity, 'knn_propagation'
                    FROM nearest
                    ON CONFLICT (entity_id, face_id) DO NOTHING
                    RETURNING 1
                )
                SELECT
                    (SELECT count(*) FROM targets)  AS faces_scanned,
                    (SELECT count(*) FROM inserted) AS linked
            """, _FACE_KNN_PROPAGATION_THRESHOLD, _FACE_KNN_PROPAGATION_BATCH)
    stats.update(dict(row))
    logger.info("face bridge knn_propagation: %s", stats)
    return stats


async def purge_unsafe_entity_face_links() -> dict:
    """Remove derived face labels that violate current safety gates."""
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        await _ensure_schema(conn)
        owner_group_rows = await conn.fetchval("""
            WITH deleted AS (
                DELETE FROM public.entity_faces ef
                USING facetracker.faces f, facetracker.images i
                WHERE f.id = ef.face_id
                  AND i.id = f.image_id
                  AND ef.method = ANY($1::text[])
                  AND COALESCE(i.face_count, $2) > $3
                RETURNING 1
            )
            SELECT count(*) FROM deleted
        """, ["media_attribution", "media_attribution_relink"],
             _UNKNOWN_FACE_COUNT, _FACE_MEDIA_ATTRIBUTION_MAX_FACES) or 0

        non_drive_xref_rows = await conn.fetchval("""
            WITH deleted AS (
                DELETE FROM public.entity_faces ef
                USING facetracker.faces f, facetracker.images i
                WHERE f.id = ef.face_id
                  AND i.id = f.image_id
                  AND ef.method = ANY($1::text[])
                  AND NOT (
                        i.file_path LIKE '/mnt/%'
                        AND i.file_hash !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                  )
                RETURNING 1
            )
            SELECT count(*) FROM deleted
        """, ["drive_cross_ref", "drive_cross_ref_knn"]) or 0

        contested_propagation_rows = await conn.fetchval("""
            WITH contested_clusters AS (
                SELECT f.cluster_id
                FROM facetracker.faces f
                JOIN public.entity_faces ef ON ef.face_id = f.id
                WHERE f.cluster_id IS NOT NULL
                  AND NOT COALESCE(f.is_junk, FALSE)
                GROUP BY f.cluster_id
                HAVING count(DISTINCT ef.entity_id) > 1
            ),
            deleted AS (
                DELETE FROM public.entity_faces ef
                USING facetracker.faces f, contested_clusters cc
                WHERE f.id = ef.face_id
                  AND f.cluster_id = cc.cluster_id
                  AND ef.method = ANY($1::text[])
                RETURNING 1
            )
            SELECT count(*) FROM deleted
        """, list(_DERIVED_PROPAGATION_METHODS)) or 0

    stats = {
        "owner_group_rows": int(owner_group_rows),
        "non_drive_xref_rows": int(non_drive_xref_rows),
        "contested_propagation_rows": int(contested_propagation_rows),
    }
    logger.info("face bridge unsafe purge: %s", stats)
    return stats


async def bridge_faces_to_entities() -> dict:
    cluster = await bridge_faces_by_cluster_propagation()
    profile = await bridge_profile_photo_faces()
    media = await bridge_media_owner_faces()
    try:
        knn = await bridge_faces_via_knn_propagation()
    except (TimeoutError, QueryCanceledError) as exc:
        logger.warning("face bridge knn_propagation skipped: %s", exc.__class__.__name__)
        knn = {
            "threshold": _FACE_KNN_PROPAGATION_THRESHOLD,
            "faces_scanned": 0,
            "linked": 0,
            "skipped": True,
            "error": exc.__class__.__name__,
        }

    purge = await purge_unsafe_entity_face_links()

    linked_total = (
        int(cluster.get("linked") or 0)
        + int(profile.get("linked") or 0)
        + int(media.get("linked") or 0)
        + int(knn.get("linked") or 0)
    )
    updated_total = int(profile.get("updated") or 0) + int(media.get("updated") or 0)
    return {
        "bridge_cluster_propagation": cluster,
        "bridge_profile_photo": profile,
        "bridge_media_attribution": media,
        "bridge_knn_propagation": knn,
        "purge_unsafe": purge,
        "bridge_linked_total": linked_total,
        "bridge_updated_total": updated_total,
    }



# ── Q2: cluster -> identity materialization ──

# A cluster must have at least this many non-junk faces to become an identity.
# Singletons (size 1) are almost always one-off detections; requiring >=2 keeps
# facetracker.identities meaningful (a "person seen more than once").
_IDENTITY_MIN_CLUSTER_SIZE = int(os.getenv("FACE_IDENTITY_MIN_CLUSTER_SIZE", "2"))


async def build_identities_from_clusters() -> dict:
    """Q2: materialize facetracker.identities (+ face_identity_map) from the
    face clusters produced by cluster_faces().

    Root cause this fixes: nothing in the codebase ever wrote facetracker.identities
    (face_worker Stage-1 only creates the schema), so identities stayed 0 even
    with 10k+ clustered faces. This builds one Identity per multi-face cluster,
    computes its centroid embedding, maps every non-junk face in the cluster to it
    (face_identity_map, assigned_by='auto_cluster'), and — when the cluster has a
    single dominant bridged entity — copies that entity's canonical_name onto the
    Identity.name so the identity is human-readable.

    Idempotent: rebuilt from scratch each pass (identities are a pure projection
    of the current clustering). face_identity_map is keyed unique on face_id.

    Returns counts. Junk faces (is_junk) are excluded."""
    import time
    _t = time.monotonic()
    analyzer = get_analyzer_pool()
    stats = {"identities": 0, "faces_mapped": 0, "named": 0}

    async with analyzer.acquire() as conn:
        await _ensure_schema(conn)
        # Clusters eligible to become identities: size >= min, non-junk faces only.
        clusters = await conn.fetch(
            """
            SELECT cluster_id, count(*) AS n
            FROM facetracker.faces
            WHERE cluster_id IS NOT NULL AND NOT is_junk AND embedding_vec IS NOT NULL
            GROUP BY cluster_id
            HAVING count(*) >= $1
            """,
            _IDENTITY_MIN_CLUSTER_SIZE,
        )
        if not clusters:
            logger.info("build_identities_from_clusters: no eligible clusters")
            return stats

        # Dominant bridged entity per cluster (for naming) — single distinct
        # entity only, else leave unnamed (ambiguous).
        ent_rows = await conn.fetch(
            """
            SELECT f.cluster_id, ef.entity_id::text AS eid, count(*) AS n
            FROM facetracker.faces f
            JOIN public.entity_faces ef ON ef.face_id = f.id
            WHERE f.cluster_id IS NOT NULL AND NOT f.is_junk
            GROUP BY f.cluster_id, ef.entity_id
            """
        )
        by_cluster: dict[int, set[str]] = {}
        for r in ent_rows:
            by_cluster.setdefault(r["cluster_id"], set()).add(r["eid"])
        dominant = {cid: next(iter(es)) for cid, es in by_cluster.items() if len(es) == 1}
        # Resolve canonical names for the dominant entities in one shot.
        names: dict[str, str] = {}
        if dominant:
            name_rows = await conn.fetch(
                "SELECT id::text AS id, canonical_name FROM entities WHERE id = ANY($1::uuid[])",
                list(set(dominant.values())),
            )
            names = {r["id"]: r["canonical_name"] for r in name_rows if r["canonical_name"]}

        # Rebuild from scratch (pure projection of current clustering).
        async with conn.transaction():
            await conn.execute("TRUNCATE facetracker.face_identity_map, facetracker.identities RESTART IDENTITY CASCADE")
            for c in clusters:
                cid = c["cluster_id"]
                eid = dominant.get(cid)
                nm = names.get(eid) if eid else None
                # Centroid = mean of the cluster's non-junk embeddings (computed
                # in SQL via pgvector AVG). label mirrors name for the UI.
                centroid = await conn.fetchval(
                    """
                    SELECT AVG(embedding_vec)::text
                    FROM facetracker.faces
                    WHERE cluster_id = $1 AND NOT is_junk AND embedding_vec IS NOT NULL
                    """,
                    cid,
                )
                identity_id = await conn.fetchval(
                    """
                    INSERT INTO facetracker.identities (name, label, is_verified, cluster_id, centroid_embedding)
                    VALUES ($1, $1, FALSE, $2, $3::vector)
                    RETURNING id
                    """,
                    nm, cid, centroid,
                )
                stats["identities"] += 1
                if nm:
                    stats["named"] += 1
                # Map every non-junk face in the cluster to this identity. The
                # highest-quality face is the primary representative.
                mapped = await conn.execute(
                    """
                    INSERT INTO facetracker.face_identity_map
                        (face_id, identity_id, similarity_to_centroid, is_primary, assigned_by, confidence)
                    SELECT f.id, $2, NULL,
                           (f.id = (SELECT id FROM facetracker.faces
                                    WHERE cluster_id = $1 AND NOT is_junk AND embedding_vec IS NOT NULL
                                    ORDER BY quality_score DESC NULLS LAST LIMIT 1)),
                           'auto_cluster', f.quality_score
                    FROM facetracker.faces f
                    WHERE f.cluster_id = $1 AND NOT f.is_junk AND f.embedding_vec IS NOT NULL
                    ON CONFLICT (face_id) DO NOTHING
                    """,
                    cid, identity_id,
                )
                # asyncpg execute returns "INSERT 0 N"; parse the count.
                try:
                    stats["faces_mapped"] += int(str(mapped).split()[-1])
                except (ValueError, IndexError):
                    pass

    stats["wall_s"] = round(time.monotonic() - _t, 1)
    logger.info("build_identities_from_clusters: %s", stats)
    return stats


