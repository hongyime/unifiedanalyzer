import json

import pytest

import src.pipeline.graph_analytics as graph_analytics
from src.pipeline.graph_analytics import _graph_profile_rows, _with_graph_analytics


def test_graph_analytics_replaces_only_owned_metadata():
    result = _with_graph_analytics(
        {"keep": "value", "community_id": "old", "graph_analytics": {"degree": 1}},
        {"degree": 2},
        None,
    )
    assert result == {"keep": "value", "graph_analytics": {"degree": 2}}


def test_graph_profile_rows_preserve_metadata_and_row_count():
    rows = _graph_profile_rows(
        {"a", "b"},
        {"a": {"keep": "a"}, "b": {"keep": "b", "community_id": "old"}},
        {"a": {"degree": 1}, "b": {"degree": 2}},
        {"a": "community-a"},
    )
    persisted = {node: json.loads(metadata) for node, metadata in rows}
    assert len(persisted) == 2
    assert persisted == {
        "a": {"keep": "a", "community_id": "community-a", "graph_analytics": {"degree": 1}},
        "b": {"keep": "b", "graph_analytics": {"degree": 2}},
    }


class _Acquire:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *_args):
        return False


class _GraphConnection:
    def __init__(self, relationships):
        self.relationships = relationships
        self.metadata_reads = 0
        self.write_batches = []

    async def fetch(self, query, *_args):
        if "FROM entity_relationships" in query:
            return self.relationships
        self.metadata_reads += 1
        return []

    async def executemany(self, _query, rows):
        self.write_batches.append(list(rows))


class _GraphPool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


@pytest.mark.asyncio
async def test_graph_persistence_bounds_writes_and_reads_metadata_once(monkeypatch):
    relationships = [
        {"entity_a_id": f"node-{index}", "entity_b_id": f"node-{index + 1}", "weight": 1}
        for index in range(500)
    ]
    conn = _GraphConnection(relationships)
    monkeypatch.setattr(graph_analytics, "get_analyzer_pool", lambda: _GraphPool(conn))

    result = await graph_analytics.compute_graph_analytics()

    assert result["nodes"] == 501
    assert conn.metadata_reads == 1
    assert [len(batch) for batch in conn.write_batches] == [500, 1]
