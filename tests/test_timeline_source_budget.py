"""Timeline build must not let one slow source starve the rest.

Regression for late Sept - 2026-12-06: the timeline phase hit the 600s phase
cap inside telegram/REPLIED every run, so whatsapp, tiktok, youtube, lemon8,
threads, facebook, website and x never got new timeline events.
"""
from datetime import datetime, timedelta, timezone

import pytest


def test_phase_timeout_defaults_and_override(monkeypatch):
    pytest.importorskip("rapidfuzz")  # incremental_runner import chain
    import src.pipeline.incremental_runner as ir

    monkeypatch.setattr(ir, "_PHASE_TIMEOUT_SECONDS", 600)
    monkeypatch.delenv("PHASE_TIMEOUT_TIMELINE", raising=False)
    monkeypatch.delenv("PHASE_TIMEOUT_GEOCODE", raising=False)
    assert ir._phase_timeout("timeline") == 3600
    assert ir._phase_timeout("geocode") == 600
    monkeypatch.setenv("PHASE_TIMEOUT_GEOCODE", "42")
    assert ir._phase_timeout("geocode") == 42
    monkeypatch.setenv("PHASE_TIMEOUT_TIMELINE", "junk")
    assert ir._phase_timeout("timeline") == 3600
    monkeypatch.setattr(ir, "_PHASE_TIMEOUT_SECONDS", 0)
    monkeypatch.delenv("PHASE_TIMEOUT_TIMELINE", raising=False)
    assert ir._phase_timeout("timeline") == 0


def test_telegram_message_queries_match_desc_nulls_last_index():
    from src.pipeline.timeline_builder import PLATFORM_QUERIES

    tg = [q for q in PLATFORM_QUERIES
          if q["source"] == "telegram" and "FROM telegram_messages m" in q["query"]]
    assert len(tg) >= 3
    for q in tg:
        assert "ORDER BY m.platform_created_at DESC NULLS LAST" in q["query"], q["event_type"]


class _Conn:
    def __init__(self, pages_by_table, clock=None, slow_table=None):
        self.pages = pages_by_table
        self.clock = clock
        self.slow_table = slow_table

    async def fetch(self, sql, *args, timeout=None):
        if self.clock is not None and f"FROM {self.slow_table}" in sql:
            self.clock[0] += 100  # each slow page "takes" 100s
        for table, pages in self.pages.items():
            if f"FROM {table}" in sql:
                return pages.pop(0) if pages else []
        return []

    async def execute(self, *a, **k):
        return None

    async def executemany(self, sql, rows):
        return None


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


def _rows(n, start):
    return [{
        "record_id": f"r{start + i}",
        "occurred_at": datetime.now(timezone.utc) - timedelta(minutes=start + i),
        "title": "t",
        "entity_ref": None,
    } for i in range(n)]


@pytest.mark.asyncio
async def test_slow_source_is_truncated_and_next_source_still_builds(monkeypatch):
    import src.pipeline.timeline_builder as tb

    slow = {"source": "slow", "event_type": "E", "time_col": "s.t",
            "query": "SELECT 1 FROM slow_table s WHERE 1=1 {where_clause} ORDER BY s.t DESC"}
    fast = {"source": "fast", "event_type": "E", "time_col": "f.t",
            "query": "SELECT 1 FROM fast_table f WHERE 1=1 {where_clause} ORDER BY f.t DESC"}
    monkeypatch.setattr(tb, "PLATFORM_QUERIES", [slow, fast])
    clock = [0]
    conn = _Conn({
        "slow_table": [_rows(2, 0), _rows(2, 10), _rows(2, 20)],
        "fast_table": [_rows(2, 0), _rows(1, 5)],
    }, clock=clock, slow_table="slow_table")
    monkeypatch.setattr(tb, "get_collector_pool", lambda: _Pool(conn))
    monkeypatch.setattr(tb, "get_analyzer_pool", lambda: _Pool(conn))

    async def _noop(*a, **k):
        return None

    async def _lookup():
        return {}

    monkeypatch.setattr(tb, "ensure_timeline_partitions", _noop)
    monkeypatch.setattr(tb, "_get_entity_lookup", _lookup)

    # Slow pages take 100s each; budget 150s -> slow source stops after two
    # pages (4 rows), the fast source still runs to completion (3 rows).
    monkeypatch.setattr(tb.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(tb, "SOURCE_BUDGET_SECONDS", 150)
    monkeypatch.setattr(tb, "BATCH_SIZE", 2)

    stats = await tb.build_timeline()

    assert "slow/E" in stats["budget_truncated"]
    assert "fast/E" not in stats.get("budget_truncated", [])
    assert stats["inserted"] == 4 + 3
    assert conn.pages["slow_table"]  # last slow page never fetched
    assert conn.pages["fast_table"] == []
