"""topical_similarity: centroids come from SQL avg(), output capped per entity.

Regression for 2026-12-03..05: the phase pulled ~190k raw embeddings into
Python (several GB) and OOM-killed the 1.5 GB scheduler on every full
resolution run; at the 0.95 threshold it also produced ~1.4M weak pairs.
"""
import json

import pytest

np = pytest.importorskip("numpy")


def test_top_k_pair_filter_keeps_each_entitys_nearest_neighbours():
    from src.pipeline.topical_similarity import _top_k_pair_filter

    sims = np.array([
        [-1.0, 0.99, 0.98, 0.97],
        [0.99, -1.0, 0.96, 0.95],
        [0.98, 0.96, -1.0, 0.90],
        [0.97, 0.95, 0.90, -1.0],
    ], dtype=np.float32)
    # k=1: 0->1, 1->0, 2->0, 3->0
    assert _top_k_pair_filter(sims, 1) == {(0, 1), (0, 2), (0, 3)}
    assert _top_k_pair_filter(sims, 0) == set()
    # k >= E-1 keeps every pair
    assert len(_top_k_pair_filter(sims, 10)) == 6


def test_collect_pairs_respects_allowed_set():
    from src.pipeline.topical_similarity import _collect_topical_similarity_pairs

    sims = np.full((3, 3), 0.99, dtype=np.float32)
    np.fill_diagonal(sims, -1.0)
    ids = ["a", "b", "c"]
    signals, stats = _collect_topical_similarity_pairs(
        ids, {i: 1 for i in ids}, sims, set(), 0.95, {(0, 1)},
    )
    assert [(s[0], s[7]) for s in signals] == [("a", "b")]
    assert stats["top_k_skipped"] == 2


class _Conn:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []
        self.inserted = []

    async def fetch(self, sql, *args):
        self.queries.append(sql)
        if "timeline_embeddings" in sql:
            return self.rows
        return []

    async def execute(self, sql, *args):
        return None

    async def executemany(self, sql, rows):
        self.inserted.extend(rows)


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False

        return _Ctx()


@pytest.mark.asyncio
async def test_emit_uses_sql_centroids_and_caps_pairs(monkeypatch):
    import src.db.connection as dbc
    from src.pipeline.topical_similarity import emit_topical_similarity_signals

    base = np.ones(4, dtype=np.float32)
    rows = []
    for i in range(5):
        v = base.copy()
        v[0] += i * 0.01  # all near-identical -> every pair above threshold
        rows.append({
            "entity_id": f"00000000-0000-0000-0000-00000000000{i}",
            "n_events": i + 1,
            "mean_emb": json.dumps(v.tolist()),
        })
    conn = _Conn(rows)
    monkeypatch.setattr(dbc, "get_analyzer_pool", lambda: _Pool(conn))
    monkeypatch.setenv("TOPICAL_MAX_PAIRS_PER_ENTITY", "1")

    stats = await emit_topical_similarity_signals()

    assert "avg(embedding)" in conn.queries[0]
    assert "GROUP BY entity_id" in conn.queries[0]
    assert stats["entities_scanned"] == 5
    assert stats["pairs_scored"] == 10
    assert 1 <= stats["signals_emitted"] <= 5
    assert stats["signals_emitted"] == len(conn.inserted)
    assert json.loads(conn.inserted[0][8])["n_events_a"] >= 1


@pytest.mark.asyncio
async def test_emit_cap_disabled_keeps_legacy_all_pairs(monkeypatch):
    import src.db.connection as dbc
    from src.pipeline.topical_similarity import emit_topical_similarity_signals

    rows = [{
        "entity_id": f"00000000-0000-0000-0000-00000000000{i}",
        "n_events": 1,
        "mean_emb": json.dumps([1.0, 0.0, 0.001 * i]),
    } for i in range(4)]
    conn = _Conn(rows)
    monkeypatch.setattr(dbc, "get_analyzer_pool", lambda: _Pool(conn))
    monkeypatch.setenv("TOPICAL_MAX_PAIRS_PER_ENTITY", "0")

    stats = await emit_topical_similarity_signals()

    assert stats["signals_emitted"] == 6
    assert "top_k_skipped" not in stats
