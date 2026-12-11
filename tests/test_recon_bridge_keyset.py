from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from src.pipeline import recon_bridge


def _uuid(n: int) -> str:
    return str(UUID(int=n))


def _dt(n: int) -> datetime:
    return datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=n)


class _PagingConn:
    def __init__(self, rows: list[dict], limit: int):
        self.rows = rows
        self.limit = limit
        self.queries: list[tuple[str, tuple]] = []

    async def fetch(self, query, *args):
        self.queries.append((query, args))
        first_seen_at, observation_id = args[0], args[1]
        observation_id = UUID(str(observation_id))
        remaining = sorted(self.rows, key=lambda row: (row["first_seen_at"], UUID(row["obs_id"])))
        remaining = [
            row
            for row in remaining
            if (row["first_seen_at"], UUID(row["obs_id"])) > (first_seen_at, observation_id)
        ]
        return remaining[: self.limit]


@pytest.mark.asyncio
async def test_random_uuid_rows_with_increasing_first_seen_at_are_fetched_across_three_ticks():
    random_ids = [_uuid(n) for n in (900, 3, 777, 42, 10000, 12)]
    rows = [{"obs_id": obs_id, "first_seen_at": _dt(index)} for index, obs_id in enumerate(random_ids)]
    conn = _PagingConn(rows, limit=2)
    cursor = recon_bridge.ReconCursor(
        first_seen_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        observation_id=_uuid(0),
    )
    seen: list[str] = []

    for _tick in range(3):
        batch = await recon_bridge._fetch_recon_rows(conn, cursor, 2)
        assert len(batch) == 2
        seen.extend(row["obs_id"] for row in batch)
        last = batch[-1]
        cursor = recon_bridge.ReconCursor(last["first_seen_at"], last["obs_id"])

    assert set(seen) == set(random_ids)
    assert len(seen) == len(set(seen)) == 6
    final_batch = await recon_bridge._fetch_recon_rows(conn, cursor, 2)
    assert final_batch == []
    query, args = conn.queries[0]
    assert "(ro.first_seen_at, ro.id) > ($1::timestamptz, $2::uuid)" in query
    assert "ORDER BY ro.first_seen_at, ro.id" in query
    assert "ro.id >" not in query
    assert "ORDER BY ro.id\n" not in query
    assert args[0] == datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert str(args[1]) == _uuid(0)


@pytest.mark.asyncio
async def test_cursor_roundtrip_stores_both_parts_under_new_key_and_old_key_is_ignored():
    stored: dict[str, str] = {}
    cursor = recon_bridge.ReconCursor(_dt(4), _uuid(999))

    class Conn:
        async def execute(self, query, *args):
            stored[args[0]] = args[1]

        async def fetchval(self, query, *args):
            return stored.get(args[0])

    conn = Conn()
    assert recon_bridge._CURSOR_KEY != "recon_bridge_since_id"

    stored["recon_bridge_since_id"] = _uuid(99999)
    assert await recon_bridge._load_cursor(conn) is None

    await recon_bridge._store_cursor(conn, cursor)
    assert recon_bridge._CURSOR_KEY in stored
    payload = json.loads(stored[recon_bridge._CURSOR_KEY])
    assert payload["first_seen_at"] == cursor.first_seen_at.isoformat()
    assert payload["observation_id"] == cursor.observation_id
    assert await recon_bridge._load_cursor(conn) == cursor


@pytest.mark.asyncio
async def test_re_run_does_not_insert_duplicate_source_records(monkeypatch):
    obs_id = _uuid(1)

    class Acquire:
        def __init__(self, conn):
            self.conn = conn

        async def __aenter__(self):
            return self.conn

        async def __aexit__(self, *_args):
            return False

    class Pool:
        def __init__(self, conn):
            self.conn = conn

        def acquire(self):
            return Acquire(self.conn)

    class CollectorConn:
        async def fetch(self, _query, *_args):
            return [{
                "obs_id": obs_id,
                "first_seen_at": _dt(1),
                "module": "SpiderFoot test",
                "observation_type": "EMAILADDR",
                "value": "lead@example.com",
                "confidence": 0.8,
                "target_type": "username",
                "target_value": "unlinked-user",
            }]

    class AnalyzerConn:
        async def fetch(self, _query, *_args):
            return [{"source_record_id": obs_id}]

    async def return_entity(_conn, _target_value):
        return "entity-id"

    async def insert_should_not_run(*_args, **_kwargs):
        raise AssertionError("duplicate insert attempted")

    monkeypatch.setattr(recon_bridge, "get_collector_pool", lambda: Pool(CollectorConn()))
    monkeypatch.setattr(recon_bridge, "get_analyzer_pool", lambda: Pool(AnalyzerConn()))
    monkeypatch.setattr(recon_bridge, "_resolve_entity", return_entity)
    monkeypatch.setattr(recon_bridge, "_insert_signal", insert_should_not_run)

    summary = await recon_bridge.bridge_recon_observations(
        dry_run=False,
        limit=10,
        since_first_seen_at=_dt(0),
        since_observation_id=_uuid(0),
    )

    assert summary["inserted"] == 0
    assert summary["already_bridged"] == 1


@pytest.mark.asyncio
async def test_already_bridged_is_set_based_per_batch():
    queried: list[list[str]] = []

    class Conn:
        async def fetch(self, query, *args):
            assert "source_record_id = ANY($1" in query or "source_record_id = ANY($1::text[])" in query
            assert "source_table = 'recon_observations'" in query
            queried.append(list(args[0]))
            return [{"source_record_id": _uuid(1)}, {"source_record_id": _uuid(3)}]

    result = await recon_bridge._already_bridged(Conn(), [_uuid(1), _uuid(2), _uuid(3), _uuid(1)])

    assert result == {_uuid(1), _uuid(3)}
    assert len(queried) == 1
    assert set(queried[0]) == {_uuid(1), _uuid(2), _uuid(3)}
