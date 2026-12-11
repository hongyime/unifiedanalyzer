"""Regression tests: signal emitters must never insert NULL entity_id (T10).

identity_signals.entity_id is NOT NULL. bio_clustering, identity_history and
threads_from_ig previously inserted NULL and failed whole phases.
"""

from __future__ import annotations

import pytest

from src.pipeline import bio_clustering, identity_history, threads_from_ig


class _Acquire:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *_args):
        return False


class _Pool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _Acquire(self.conn)


class _CollectorConn:
    def __init__(self, membership_rows: list[dict], entity_by_key: dict):
        self.membership_rows = membership_rows
        self.entity_by_key = entity_by_key

    async def fetch(self, sql, *args):
        if "bio_ngram_index" in sql and "GROUP BY" in sql:
            return [{"ngram_hash": b"hash", "ngram_text": "hello world today now", "ngram_length": 5, "n": 3}]
        if "FROM bio_ngram_index" in sql:
            return self.membership_rows
        return []

    async def fetchval(self, sql, *args):
        return self.entity_by_key.get((args[0], args[1]))


class _AnalyzerConn:
    def __init__(self):
        self.executed: list[str] = []
        self.rows: list[tuple] = []

    async def fetch(self, sql, *args):
        if "entity_platform_links" in sql:
            return []
        return []

    async def fetchval(self, sql, *args):
        return {"known-user": "entity-known"}.get(str(args[0])) or {"known-user": "entity-known"}.get(str(args[1]))

    async def execute(self, sql, *args):
        self.executed.append(sql)
        return ""

    async def executemany(self, sql, rows):
        self.rows.extend(rows)
        return ""


@pytest.mark.asyncio
async def test_bio_clustering_skips_unresolved_members_instead_of_null_entity(monkeypatch):
    collector = _CollectorConn(
        membership_rows=[
            {"platform": "telegram", "platform_uid": "known-user"},
            {"platform": "instagram", "platform_uid": "unknown-user"},
            {"platform": "x", "platform_uid": "also-unknown"},
        ],
        entity_by_key={("telegram", "known-user"): "entity-known"},
    )
    analyzer = _AnalyzerConn()
    monkeypatch.setattr(bio_clustering, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(bio_clustering, "get_analyzer_pool", lambda: _Pool(analyzer))

    stats = await bio_clustering._emit_cluster_signals(_Pool(collector), _Pool(analyzer))

    assert stats["pairs_emitted"] >= 0
    assert all(row[0] is not None for row in analyzer.rows)


@pytest.mark.asyncio
async def test_identity_history_never_inserts_null_entity(monkeypatch):
    changes = [{
        "source_table": "telegram_user_changes",
        "source_platform": "telegram",
        "user_id": "111",
        "field": "username",
        "old_value": "oldhandlelong",
        "new_value": "newhandlelong",
        "detected_at": None,
    }]

    class Collector:
        def acquire(self):
            return _Acquire(self)

        async def fetch(self, sql, *args):
            if "telegram_users" in sql and "oldhandlelong" in str(args):
                return [{"target_id": "222"}]
            if "instagram_profiles" in sql:
                return [{"target_id": "222"}]
            return []

    class Analyzer:
        def __init__(self):
            self.rows: list[tuple] = []

        def acquire(self):
            return _Acquire(self)

        async def fetchval(self, sql, *args):
            return {"111": "entity-src", "222": "entity-dst"}.get(str(args[0])) or {"111": "entity-src", "222": "entity-dst"}.get(str(args[1]))

        async def execute(self, sql, *args):
            return ""

        async def executemany(self, sql, rows):
            self.rows.extend(rows)
            return ""

    collector = Collector()
    analyzer = Analyzer()
    monkeypatch.setattr(identity_history, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(identity_history, "get_analyzer_pool", lambda: _Pool(analyzer))
    monkeypatch.setattr(identity_history, "_fetch_recent_changes", lambda _c: _coro(changes))

    summary = await identity_history.run_identity_history()

    assert summary["username_signals"] == 1
    assert analyzer.rows and all(row[0] is not None for row in analyzer.rows)


async def _coro(value):
    return value


@pytest.mark.asyncio
async def test_threads_from_ig_skips_signal_when_entity_unresolved(monkeypatch):
    class Collector:
        async def fetch(self, sql, *args):
            return [{"platform_user_id": "ig-1", "username": "someone"}]

        async def execute(self, sql, *args):
            return ""

    class Analyzer:
        def __init__(self):
            self.executed: list[tuple[str, tuple]] = []

        async def fetchval(self, sql, *args):
            return None

        async def execute(self, sql, *args):
            self.executed.append((sql, args))
            return ""

    collector = Collector()
    analyzer = Analyzer()
    monkeypatch.setattr(threads_from_ig, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(threads_from_ig, "get_analyzer_pool", lambda: _Pool(analyzer))

    async def fake_probe(_client, _username):
        return {"exists": True, "bio": "hi", "avatar_url": None, "follower_count": 1, "is_verified": False, "error": None}

    monkeypatch.setattr(threads_from_ig, "_probe_one", fake_probe)
    monkeypatch.setattr(threads_from_ig.asyncio, "sleep", lambda *_a, **_k: _coro(None))

    summary = await threads_from_ig.run_threads_from_ig()

    assert summary["probed"] == 1
    assert summary["signals_emitted"] == 0
    assert not any("INSERT INTO identity_signals" in sql for sql, _args in analyzer.executed)
