"""Any-source media selection must share the batch across sources.

Regression 2026-12-06: website images (~10k/day) filled every phash/exif/face
batch; instagram, facebook, x, tiktok, pinterest and snapchat media got none.
"""
import asyncio

import src.pipeline.media_common as mc


def _row(source, i, content_type="photo"):
    return {"id": f"{source}-{content_type}-{i}", "source": source, "entity_id": None,
            "entity_name": None, "content_type": content_type,
            "file_path": f"/m/{source}/{i}"}


class _Conn:
    def __init__(self, by_source, done=()):
        # by_source: {source: [rows]}; rows carry their own content_type
        self.by_source = by_source
        self.done = set(done)
        self.calls = []

    async def fetch(self, sql, *args):
        self.calls.append(sql)
        if "SELECT DISTINCT source, content_type" in sql:
            return [{"source": s, "content_type": ct}
                    for s, rows in self.by_source.items()
                    for ct in {r["content_type"] for r in rows}]
        if "FROM media_analysis" in sql:
            return [{"media_item_id": i} for i in args[1] if i in self.done]
        if "WHERE source = $1 AND content_type = $2" in sql:
            source, ct, limit, _window_days = args
            assert "collected_at >= NOW()" in sql
            return [r for r in self.by_source.get(source, []) if r["content_type"] == ct][:limit]
        raise AssertionError(sql)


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


def test_any_source_batch_is_round_robin(monkeypatch):
    conn = _Conn({
        "website": [_row("website", i) for i in range(50)],
        "instagram": [_row("instagram", i) for i in range(3)],
        "pinterest": [_row("pinterest", i) for i in range(2)],
    }, done={"website-photo-0"})
    monkeypatch.setattr(mc, "get_collector_pool", lambda: _Pool(conn))
    monkeypatch.setattr(mc, "get_analyzer_pool", lambda: _Pool(conn))
    mc._fair_source_cache.update(at=0.0, pairs={})

    items = asyncio.run(mc.fetch_unprocessed_media([(None, "photo")], "phash", limit=6))

    sources = [i["source"] for i in items]
    # rounds: (ig-0, pin-0, web-0 done), (ig-1, pin-1, web-1), (ig-2)
    assert sources == ["instagram", "pinterest", "instagram", "pinterest", "website", "instagram"]
    assert "website-photo-0" not in {i["id"] for i in items}


def test_source_discovery_is_cached(monkeypatch):
    conn = _Conn({"instagram": [_row("instagram", 0)]})
    monkeypatch.setattr(mc, "get_collector_pool", lambda: _Pool(conn))
    monkeypatch.setattr(mc, "get_analyzer_pool", lambda: _Pool(conn))
    mc._fair_source_cache.update(at=0.0, pairs={})

    asyncio.run(mc.fetch_unprocessed_media([(None, "photo")], "phash", limit=1))
    asyncio.run(mc.fetch_unprocessed_media([(None, "photo")], "exif_gps", limit=1))

    assert sum("SELECT DISTINCT source, content_type" in c for c in conn.calls) == 1


def test_earlier_content_type_cannot_starve_later_one(monkeypatch):
    # phash lists (None, "image") before (None, "photo"); website images used
    # to fill the whole batch so instagram photos were never reached.
    conn = _Conn({
        "website": [_row("website", i, "image") for i in range(50)],
        "instagram": [_row("instagram", i, "photo") for i in range(5)],
    })
    monkeypatch.setattr(mc, "get_collector_pool", lambda: _Pool(conn))
    monkeypatch.setattr(mc, "get_analyzer_pool", lambda: _Pool(conn))
    mc._fair_source_cache.update(at=0.0, pairs={})

    items = asyncio.run(mc.fetch_unprocessed_media(
        [(None, "image"), (None, "photo")], "phash", limit=4))

    assert [i["source"] for i in items] == ["instagram", "website", "instagram", "website"]


def test_explicit_source_priority_is_kept(monkeypatch):
    assert mc._group_any_source_pairs(
        [("search", "image"), (None, "image"), (None, "photo"), ("telegram", "photo")]
    ) == [("search", "image"), (mc._FAIR_GROUP, ["image", "photo"]), ("telegram", "photo")]
