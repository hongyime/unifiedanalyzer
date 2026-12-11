from __future__ import annotations

from datetime import datetime, timezone

import asyncpg
import pytest

from src.pipeline.data_quality_ledger import _raw_stages


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _Conn:
    def __init__(self, counts: dict[str, int], latest: datetime, slow_tables: set[str] | None = None):
        self.counts = counts
        self.latest = latest
        self.slow_tables = slow_tables or set()
        self.executed: list[str] = []

    async def execute(self, sql, *_args):
        self.executed.append(sql)
        return ""

    def transaction(self):
        return _Transaction()

    async def fetchrow(self, sql, *_args):
        table = _table_from_sql(sql)
        if table in self.slow_tables:
            raise asyncpg.QueryCanceledError("canceling statement due to statement timeout")
        count = self.counts.get(table, 0)
        return {"count": count, "latest": self.latest if count else None}

    async def fetch(self, sql, *_args):
        if "FROM media_items" in sql:
            count = self.counts.get("media_items", 0)
            return [{"source": _args[0][0] if _args and _args[0] else "facebook", "count": count, "latest": self.latest}] if count else []
        if "FROM browser_ingest_events" in sql:
            count = self.counts.get("browser_ingest_events", 0)
            return [{"source": _args[0][0] if _args and _args[0] else "facebook", "count": count, "latest": self.latest}] if count else []
        raise AssertionError(f"unexpected fetch SQL: {sql}")


def _table_from_sql(sql: str) -> str:
    marker = " FROM "
    if marker not in sql:
        return ""
    return sql.split(marker, 1)[1].split(None, 1)[0].strip()


@pytest.mark.asyncio
async def test_source_only_tables_report_count_and_latest_at():
    latest = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    conn = _Conn({"airbnb_listings": 3}, latest)

    stages = await _raw_stages(conn, ["airbnb"], {"airbnb_listings"}, 24)

    assert stages["airbnb"]["count"] == 3
    assert stages["airbnb"]["latest_at"] == latest.isoformat()
    assert any(signal["table"] == "airbnb_listings" and signal["count"] == 3 for signal in stages["airbnb"]["signals"])


@pytest.mark.asyncio
async def test_shared_and_existing_tables_are_not_double_counted():
    latest = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    counts = {
        "facebook_posts": 4,
        "media_items": 2,
        "browser_ingest_events": 1,
    }
    available = set(counts)
    conn = _Conn(counts, latest)

    stages = await _raw_stages(conn, ["facebook"], available, 24)

    assert stages["facebook"]["count"] == 7
    facebook_posts = [s for s in stages["facebook"]["signals"] if s["table"] == "facebook_posts"]
    media_items = [s for s in stages["facebook"]["signals"] if s["table"] == "media_items"]
    browser_events = [s for s in stages["facebook"]["signals"] if s["table"] == "browser_ingest_events"]
    assert len(facebook_posts) == 1
    assert len(media_items) == 1
    assert len(browser_events) == 1
    assert sum(s.get("count", 0) for s in stages["facebook"]["signals"] if s["table"] == "facebook_posts") == 4
    assert sum(s.get("count", 0) for s in stages["facebook"]["signals"] if s["table"] == "media_items") == 2
    assert sum(s.get("count", 0) for s in stages["facebook"]["signals"] if s["table"] == "browser_ingest_events") == 1


@pytest.mark.asyncio
async def test_one_slow_table_does_not_fail_or_block_other_queries():
    latest = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    conn = _Conn({"airbnb_listings": 3, "airbnb_hosts": 1}, latest, slow_tables={"airbnb_listings"})

    stages = await _raw_stages(conn, ["airbnb"], {"airbnb_listings", "airbnb_hosts"}, 24)

    assert stages["airbnb"]["count"] == 1
    slow = [s for s in stages["airbnb"]["signals"] if s["table"] == "airbnb_listings"]
    assert slow and slow[0].get("timed_out") is True
    fast = [s for s in stages["airbnb"]["signals"] if s["table"] == "airbnb_hosts"]
    assert fast and fast[0]["count"] == 1
    assert any("statement_timeout" in statement for statement in conn.executed)
