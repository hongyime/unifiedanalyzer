"""content_fingerprint must not load whole collector tables into Python.

Regression 2026-12-08: every telegram message (2.3M rows) was fetched and
the 1.5 GB scheduler was OOM-killed in this phase.
"""
import asyncio

import src.pipeline.content_fingerprint as cf


class _Conn:
    def __init__(self):
        self.sql = []

    async def fetch(self, sql, *args):
        self.sql.append((sql, args))
        if "FROM entity_platform_links" in sql:
            return [{"entity_id": "e1", "source": "telegram", "platform_id": "111"}]
        return []

    async def fetchrow(self, *a, **k):
        return None

    async def execute(self, *a, **k):
        return None

    async def executemany(self, *a, **k):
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


def test_collector_reads_are_filtered_to_linked_ids_and_capped(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(cf, "get_collector_pool", lambda: _Pool(conn))
    monkeypatch.setattr(cf, "get_analyzer_pool", lambda: _Pool(conn))
    monkeypatch.setenv("CONTENT_FINGERPRINT_MAX_TEXTS_PER_ENTITY", "7")

    asyncio.run(cf.fingerprint_content())

    tg = [(sql, args) for sql, args in conn.sql if "FROM telegram_messages" in sql]
    assert len(tg) == 1
    sql, args = tg[0]
    assert "= ANY($1::text[])" in sql and "rn <= $2" in sql
    assert args[0] == ["111"] and args[1] == 7
    # sources with no linked accounts are not queried at all
    assert not any("FROM tiktok_posts" in s for s, _ in conn.sql)
