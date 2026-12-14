"""Axis-1 MVP: cross-entity `topical_similarity` identity signal.

Fires when two entities' timeline embeddings cluster around the same
topic centroid (cosine >= TOPICAL_SIMILARITY_THRESHOLD). Weak evidence
by design — topical overlap is common among people in the same industry
or subculture, so this signal is registered with weight 0.15 in
identity_scorer._TYPE_WEIGHT (weaker than stylistic content_similarity
at 0.30) and NOT added to auto_labeler._HARD_SIGNALS.

Runs AFTER content_embedding (which populates timeline_embeddings) and
BEFORE identity_scoring. Reads only embeddings that already exist —
never triggers the embedder itself, so a missing model on the first run
just yields zero signals until the embed phase catches up.

Persistence: delete-then-executemany, one row per normalized (a<b)
entity pair, target_platform=NULL, target_record_id=entity_b_uuid_text
per spec.

Blocking-set filter: (a) skip self-pairs; (b) skip pairs already
dismissed by human labels (not auto-labels — those are training data,
not merges). The scorer additionally suppresses dismissed pairs at
scoring time, but suppressing them here saves the write.

Cost: O(E^2) in the number of entities WITH embeddings. For the 5k-10k
active entity range this is bounded (< 100M comparisons on 384-d
centroids, ~1-2s on numpy). If the count grows further, gate on entity
watch_status or precompute a coarse LSH index.
"""
import json
import logging
import os

logger = logging.getLogger(__name__)


def _collect_topical_similarity_pairs(
    entity_ids_sorted: list[str], n_events_map: dict[str, int], sims,
    dismissed: set[tuple[str, str]], threshold: float,
    allowed: set[tuple[int, int]] | None = None,
) -> tuple[list[tuple], dict[str, int]]:
    """Build pairs in the same row-major order without scanning each score in Python."""
    import numpy as np

    stats = {
        "pairs_scored": 0,
        "below_threshold_skipped": 0,
        "dismissed_skipped": 0,
    }
    if allowed is not None:
        stats["top_k_skipped"] = 0
    new_signals: list[tuple] = []
    E = len(entity_ids_sorted)
    for i in range(E):
        a = entity_ids_sorted[i]
        row = sims[i, i + 1:]
        # The old loop compared float(score) to a Python float threshold.
        # Promote the row before comparing so float32 threshold rounding does
        # not admit scores that the old Python comparison rejected. Negating
        # the '<' test also preserves the old behavior for NaN scores.
        above = np.flatnonzero(~(row.astype(np.float64) < threshold))
        stats["pairs_scored"] += row.size
        stats["below_threshold_skipped"] += row.size - above.size
        for rel in above.tolist():
            j = i + 1 + int(rel)
            b = entity_ids_sorted[j]
            if allowed is not None and (i, j) not in allowed:
                stats["top_k_skipped"] += 1
                continue
            if (a, b) in dismissed:
                stats["dismissed_skipped"] += 1
                continue
            score = float(row[int(rel)])
            value_json = json.dumps({
                "n_events_a": n_events_map[a],
                "n_events_b": n_events_map[b],
                "model": "intfloat/multilingual-e5-small",
            })
            new_signals.append((
                a,
                "topical_similarity",
                "analyzer",
                "timeline_embeddings",
                None,
                None,
                None,
                b,
                value_json,
                round(score, 4),
            ))
    return new_signals, stats


def _top_k_pair_filter(sims, k: int) -> set[tuple[int, int]]:
    """Index pairs (i<j) where j is among i's k most similar entities or vice
    versa. Caps output at E*k pairs: at the 0.95 threshold e5-small centroids
    produced ~1.4M pairs for ~7k entities (2026-12-06), far beyond the ~5k this
    weak (0.15) signal was sized for."""
    import numpy as np

    E = sims.shape[0]
    k = min(k, E - 1)
    keep: set[tuple[int, int]] = set()
    if k <= 0:
        return keep
    for i in range(E):
        row = sims[i]
        top = np.argpartition(-row, k)[:k] if k < E else np.arange(E)
        for j in top.tolist():
            if j == i:
                continue
            keep.add((i, j) if i < j else (j, i))
    return keep


async def emit_topical_similarity_signals() -> dict:
    """Emit topical_similarity identity_signals rows.

    Returns stats {"entities_scanned", "pairs_scored", "signals_emitted",
    "below_threshold_skipped", "dismissed_skipped"}.
    """
    import numpy as np
    from src.db.connection import get_analyzer_pool
    from src.pipeline.retrieval_contract import CANDIDATE_K, OUTPUT_N

    # 0.95 default (raised from 0.85 on 2026-07-12): multilingual-e5-small
    # centroids of entity timelines cluster tightly (generic social-media text),
    # so 0.85 fired on ~62% of all pairs — flooding the scorer/review queue with
    # ~46k weak topical signals. 0.95 keeps only the most topically-aligned ~7%
    # (~5k), where this weak (0.15) corroborating signal is actually meaningful.
    threshold = float(os.getenv("TOPICAL_SIMILARITY_THRESHOLD", "0.95") or 0.95)
    max_events = min(int(os.getenv("TOPICAL_MAX_EVENTS_PER_ENTITY", "200") or 200), CANDIDATE_K)
    # Keep only each entity's k nearest topical neighbours (0 disables).
    _raw_pairs = int(os.getenv("TOPICAL_MAX_PAIRS_PER_ENTITY", "3") or 0)
    max_pairs_per_entity = min(_raw_pairs, OUTPUT_N) if _raw_pairs > 0 else 0

    stats = {
        "entities_scanned": 0,
        "pairs_scored": 0,
        "signals_emitted": 0,
        "below_threshold_skipped": 0,
        "dismissed_skipped": 0,
    }

    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        # Cap per entity via a windowed row_number over the most recent K
        # events, then average in Postgres (pgvector avg(vector)). Pulling the
        # raw per-event vectors into Python as text + float lists cost ~3 GB
        # for ~190k rows and OOM-killed the 1.5 GB scheduler on every full
        # resolution run (2026-12-03..05); centroids are E x 384 floats.
        rows = await conn.fetch(
            """
            WITH ranked AS (
                SELECT te.entity_id,
                       te.embedding,
                       row_number() OVER (
                           PARTITION BY te.entity_id ORDER BY te.occurred_at DESC
                       ) AS rn
                FROM timeline_embeddings te
                -- Only entities that STILL exist. timeline_embeddings.entity_id is
                -- copied at embed time and can go stale after an entity merge/delete;
                -- emitting a topical_similarity signal for a vanished entity violates
                -- identity_signals_entity_id_fkey and aborts the whole phase.
                JOIN entities e ON e.id = te.entity_id
                WHERE te.entity_id IS NOT NULL
            )
            SELECT entity_id::text AS entity_id,
                   count(*)::int AS n_events,
                   avg(embedding)::text AS mean_emb
            FROM ranked
            WHERE rn <= $1
            GROUP BY entity_id
            """,
            max_events,
        )

        # Human dismissals — same filter used by identity_scorer. Auto-labels
        # are training data, NOT dismissals, so exclude anything with source
        # starting 'auto_'.
        dismissed_rows = await conn.fetch(
            """
            SELECT entity_a::text AS a, entity_b::text AS b
            FROM identity_labels
            WHERE label = 0 AND (source IS NULL OR source NOT LIKE 'auto\\_%' ESCAPE '\\')
            """
        )
        dismissed = {(r["a"], r["b"]) for r in dismissed_rows}

    if not rows:
        logger.info("topical_similarity: no timeline_embeddings yet, skipping")
        return stats

    # pgvector's text form is '[f,f,...]' (JSON-array-compatible). The mean
    # is computed in SQL; only re-normalisation happens here.
    means: dict[str, "np.ndarray"] = {}
    n_events_map: dict[str, int] = {}
    for r in rows:
        eid = r["entity_id"]
        try:
            vec = json.loads(r["mean_emb"])
        except (TypeError, json.JSONDecodeError):
            continue
        means[eid] = np.asarray(vec, dtype=np.float32)
        n_events_map[eid] = int(r["n_events"])

    stats["entities_scanned"] = len(means)
    if len(means) < 2:
        return stats

    entity_ids_sorted = sorted(means.keys())
    centroids: list["np.ndarray"] = []
    for eid in entity_ids_sorted:
        centroid = means[eid]
        # Embeddings are already L2-normalized. Mean of unit vectors is not
        # itself unit-norm, so re-normalise the centroid before cosine math.
        norm = float(np.linalg.norm(centroid))
        if norm < 1e-9:
            # Degenerate — antiparallel unit vectors cancel out. Skip.
            centroid = np.zeros_like(centroid)
        else:
            centroid = centroid / norm
        centroids.append(centroid)

    C = np.stack(centroids, axis=0)  # (E, 384)
    # Cosine similarity matrix (E, E). Symmetric; upper triangle only.
    sims = C @ C.T
    np.fill_diagonal(sims, -1.0)  # so max isn't self

    allowed = (
        _top_k_pair_filter(sims, max_pairs_per_entity)
        if max_pairs_per_entity > 0 else None
    )
    new_signals, pair_stats = _collect_topical_similarity_pairs(
        entity_ids_sorted, n_events_map, sims, dismissed, threshold, allowed,
    )
    stats.update(pair_stats)

    async with analyzer.acquire() as conn:
        await conn.execute(
            "DELETE FROM identity_signals WHERE signal_type = 'topical_similarity'"
        )
        if new_signals:
            await conn.executemany(
                """
                INSERT INTO identity_signals
                    (entity_id, signal_type, source_platform, source_table, source_column,
                     source_record_id, target_platform, target_record_id, value, confidence)
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                """,
                new_signals,
            )

    stats["signals_emitted"] = len(new_signals)
    logger.info("topical_similarity: %s", stats)
    return stats
