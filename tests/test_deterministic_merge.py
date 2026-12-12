"""Deterministic convergence must merge split IG/Threads entities exactly once."""
from __future__ import annotations

import pytest

from src.pipeline.deterministic_merge import converge_deterministic_pairs


class _Acquire:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *_args):
        return False


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _Conn:
    def __init__(self):
        self.executed: list[tuple[str, tuple]] = []
        self.calls: list[str] = []

    def transaction(self):
        return _Transaction()

    async def fetch(self, sql, *args):
        if "entity_platform_links a" in sql:
            return [{
                "ig_entity": "ig-entity", "ig_pid": "111",
                "th_entity": "th-entity", "th_pid": "alice",
            }]
        return []

    async def fetchval(self, sql, *args):
        self.calls.append(sql)
        if "FROM entities" in sql:
            return "ig-entity"
        if "count(*) FROM entity_platform_links" in sql:
            return 3
        return None

    async def execute(self, sql, *args):
        self.executed.append((sql, args))
        return ""


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


@pytest.mark.asyncio
async def test_converges_split_ig_threads_pair_once(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(
        "src.pipeline.deterministic_merge.get_analyzer_pool", lambda: _Pool(conn)
    )

    stats = await converge_deterministic_pairs(limit=10)

    assert stats == {"pairs_scanned": 1, "pairs_converged": 1, "links_moved": 3}
    sqls = [sql for sql, _args in conn.executed]
    assert any("UPDATE entity_platform_links SET entity_id" in sql for sql in sqls)
    assert any("DELETE FROM entities" in sql for sql in sqls)
    assert any("deterministic_instagram_threads_linked" in sql for sql in sqls)
