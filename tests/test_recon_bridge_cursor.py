from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from src.pipeline import recon_bridge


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


class _Connection:
    def __init__(self, *, rows=None, cursor=None, cursor_exists=True):
        self.rows = rows or []
        self.saved_cursor = cursor
        self.cursor_exists = cursor_exists
        self.fetch_since = "unset"
        self.fetch_observation_id = "unset"
        self.cursor_checks = []
        self.state_reads = 0
        self.cursor_writes = []

    async def fetch(self, query, *args):
        if "FROM identity_signals" in query:
            return []
        if "FROM entity_platform_links" in query:
            return []
        assert "FROM recon_observations ro" in query
        self.fetch_since = args[0]
        self.fetch_observation_id = args[1]
        return self.rows

    async def fetchval(self, query, *args):
        if "FROM pipeline_state" in query:
            self.state_reads += 1
            return self.saved_cursor
        if "SELECT EXISTS" in query:
            self.cursor_checks.append(args[0])
            return self.cursor_exists
        if "FROM entity_platform_links" in query:
            return None
        if "FROM identity_signals" in query:
            return None
        raise AssertionError(f"unexpected fetchval query: {query}")

    async def execute(self, query, *args):
        assert "INSERT INTO pipeline_state" in query
        self.cursor_writes.append(args)
        self.saved_cursor = args[1]


def _dt(minutes: int = 0) -> datetime:
    return datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes)


def _observation(obs_id: str, first_seen_at: datetime | None = None) -> dict:
    return {
        "obs_id": obs_id,
        "target_id": "target-id",
        "module": "SpiderFoot test",
        "observation_type": "EMAILADDR",
        "value": "lead@example.com",
        "confidence": 0.8,
        "raw_json": None,
        "target_type": "username",
        "target_value": "unlinked-user",
        "scope_json": None,
        "first_seen_at": first_seen_at or _dt(),
    }


def _uuid(last: int) -> str:
    return f"00000000-0000-0000-0000-{last:012d}"


def _stored(cursor: recon_bridge.ReconCursor) -> str:
    return json.dumps(recon_bridge._cursor_payload(cursor))


@pytest.mark.asyncio
async def test_scheduler_style_tick_loads_and_advances_persisted_cursor(monkeypatch):
    previous = recon_bridge.ReconCursor(_dt(1), _uuid(5))
    last = recon_bridge.ReconCursor(_dt(2), _uuid(10))
    collector = _Connection(rows=[_observation(last.observation_id, last.first_seen_at)])
    analyzer = _Connection(cursor=_stored(previous))
    monkeypatch.setattr(recon_bridge, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(recon_bridge, "get_analyzer_pool", lambda: _Pool(analyzer))

    summary = await recon_bridge.bridge_recon_observations(dry_run=False, limit=1000)

    assert collector.fetch_since == previous.first_seen_at
    assert collector.fetch_observation_id == previous.observation_id
    assert analyzer.cursor_writes == [(recon_bridge._CURSOR_KEY, _stored(last))]
    assert summary["cursor"] == recon_bridge._cursor_payload(last)
    assert summary["orphaned_no_entity"] == 1


@pytest.mark.asyncio
async def test_missing_persisted_cursor_restarts_from_null(monkeypatch):
    last = recon_bridge.ReconCursor(_dt(2), _uuid(10))
    collector = _Connection(rows=[_observation(last.observation_id, last.first_seen_at)])
    analyzer = _Connection(cursor=_uuid(5))
    monkeypatch.setattr(recon_bridge, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(recon_bridge, "get_analyzer_pool", lambda: _Pool(analyzer))

    summary = await recon_bridge.bridge_recon_observations(dry_run=False, limit=10)

    initial = recon_bridge._initial_cursor()
    assert collector.fetch_since == initial.first_seen_at
    assert collector.fetch_observation_id == initial.observation_id
    assert analyzer.cursor_writes == [(recon_bridge._CURSOR_KEY, _stored(last))]
    assert summary["cursor"] == recon_bridge._cursor_payload(last)


@pytest.mark.asyncio
async def test_empty_tick_keeps_saved_cursor(monkeypatch):
    saved = recon_bridge.ReconCursor(_dt(1), _uuid(5))
    collector = _Connection(cursor_exists=True)
    analyzer = _Connection(cursor=_stored(saved))
    monkeypatch.setattr(recon_bridge, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(recon_bridge, "get_analyzer_pool", lambda: _Pool(analyzer))

    summary = await recon_bridge.bridge_recon_observations(dry_run=False, limit=10)

    assert summary["input_rows"] == 0
    assert summary["cursor"] == recon_bridge._cursor_payload(saved)
    assert analyzer.cursor_writes == []


@pytest.mark.asyncio
async def test_explicit_keyset_is_ephemeral_and_overrides_saved_cursor(monkeypatch):
    explicit = recon_bridge.ReconCursor(_dt(3), _uuid(7))
    last = recon_bridge.ReconCursor(_dt(4), _uuid(10))
    collector = _Connection(rows=[_observation(last.observation_id, last.first_seen_at)])
    analyzer = _Connection(cursor=_stored(recon_bridge.ReconCursor(_dt(1), _uuid(5))))
    monkeypatch.setattr(recon_bridge, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(recon_bridge, "get_analyzer_pool", lambda: _Pool(analyzer))

    summary = await recon_bridge.bridge_recon_observations(
        dry_run=False,
        limit=10,
        since_first_seen_at=explicit.first_seen_at,
        since_observation_id=explicit.observation_id,
    )

    assert collector.fetch_since == explicit.first_seen_at
    assert collector.fetch_observation_id == explicit.observation_id
    assert collector.cursor_checks == []
    assert analyzer.state_reads == 0
    assert analyzer.cursor_writes == []
    assert summary["cursor"] == recon_bridge._cursor_payload(last)


@pytest.mark.asyncio
async def test_failed_signal_insert_does_not_advance_cursor(monkeypatch):
    saved = recon_bridge.ReconCursor(_dt(1), _uuid(5))
    attempted = recon_bridge.ReconCursor(_dt(2), _uuid(10))
    collector = _Connection(rows=[_observation(attempted.observation_id, attempted.first_seen_at)])
    analyzer = _Connection(cursor=_stored(saved))
    monkeypatch.setattr(recon_bridge, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(recon_bridge, "get_analyzer_pool", lambda: _Pool(analyzer))
    monkeypatch.setattr(recon_bridge, "_resolve_entity", _return_entity)
    monkeypatch.setattr(recon_bridge, "_already_bridged", _not_bridged)
    monkeypatch.setattr(recon_bridge, "_insert_signal", _fail_insert)

    summary = await recon_bridge.bridge_recon_observations(dry_run=False, limit=10)

    assert summary["insert_failures"] == 1
    assert summary["cursor"] == recon_bridge._cursor_payload(saved)
    assert analyzer.cursor_writes == []


async def _return_entity(_conn, _target_value):
    return "entity-id"


async def _not_bridged(_conn, _obs_ids):
    return set()


async def _fail_insert(*_args, **_kwargs):
    raise RuntimeError("simulated database insert failure")
