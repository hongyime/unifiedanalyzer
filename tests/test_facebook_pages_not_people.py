from __future__ import annotations

import pytest

from src.pipeline import facebook_author_resolver
from src.pipeline.entity_resolver import load_platform_profiles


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


class _ProfileConn:
    def __init__(self, facebook_rows: list[dict]):
        self.facebook_rows = facebook_rows

    async def fetch(self, sql, *_args):
        if "FROM facebook_profiles" in sql:
            return self.facebook_rows
        return []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_person", "should_load"),
    [(False, False), (True, True), (None, True)],
)
async def test_facebook_page_is_not_loaded_as_person(monkeypatch, is_person, should_load):
    monkeypatch.setattr(
        "src.pipeline.entity_resolver.get_collector_pool",
        lambda: _Pool(_ProfileConn([{
            "platform_user_id": "page-id",
            "username": "page-user",
            "display_name": "Page name",
            "is_person": is_person,
        }])),
    )

    by_username, no_username = await load_platform_profiles()

    facebook_profiles = [p for p in [*no_username, *[p for group in by_username.values() for p in group]] if p.source == "facebook"]
    assert bool(facebook_profiles) is should_load


class _Transaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _AuthorCollector:
    def __init__(self, rows: list[dict]):
        self.rows = rows

    async def fetch(self, _sql, *_args, **_kwargs):
        return self.rows


class _AuthorAnalyzer:
    def __init__(self):
        self.entity_rows: list[tuple] = []
        self.link_rows: list[tuple] = []

    async def fetch(self, sql, *_args):
        if "FROM entity_platform_links" in sql:
            return []
        if "RETURNING entity_id::text" in sql:
            return [{"entity_id": entity_id} for entity_id in _args[0]]
        raise AssertionError(sql)

    async def executemany(self, sql, rows):
        if "INSERT INTO entities" in sql:
            self.entity_rows = list(rows)
        elif "UNNEST" in sql:
            self.link_rows = list(rows)
        return ""

    async def execute(self, _sql, *_args):
        return ""

    def transaction(self):
        return _Transaction()


@pytest.mark.asyncio
async def test_facebook_author_resolver_does_not_create_or_merge_page(monkeypatch):
    collector = _AuthorCollector([
        {"author_username": "page-user", "platform_id": "page-id", "display_name": "Page name", "is_person": False},
        {"author_username": "person-user", "platform_id": "person-id", "display_name": "Person name", "is_person": True},
        {"author_username": "unknown-user", "platform_id": "unknown-id", "display_name": "Unknown name", "is_person": None},
    ])
    analyzer = _AuthorAnalyzer()
    monkeypatch.setattr(facebook_author_resolver, "get_collector_pool", lambda: _Pool(collector))
    monkeypatch.setattr(facebook_author_resolver, "get_analyzer_pool", lambda: _Pool(analyzer))

    stats = await facebook_author_resolver.resolve_facebook_author_entities()

    created_names = {row[1] for row in analyzer.entity_rows}
    assert "Page name" not in created_names
    assert {"Person name", "Unknown name"}.issubset(created_names)
    assert stats["entities_created"] == 2
    assert not any(row[3] == "page-id" for row in analyzer.link_rows)


def test_page_only_selection_requires_no_other_active_links_and_preserves_multi_link_entities():
    from src.pipeline.facebook_pages import select_page_only_entity_ids

    pages = [{"platform_user_id": "page-id", "username": "page-user"}]
    links = [
        {"id": "1", "entity_id": "page-only", "source": "facebook", "platform_id": "page-id", "platform_username": "page-user", "retracted_at": None},
        {"id": "2", "entity_id": "multi", "source": "facebook", "platform_id": "page-id", "platform_username": "page-user", "retracted_at": None},
        {"id": "3", "entity_id": "multi", "source": "instagram", "platform_id": "person", "platform_username": "person", "retracted_at": None},
        {"id": "4", "entity_id": "person", "source": "facebook", "platform_id": "person-id", "platform_username": "person", "retracted_at": None},
    ]

    assert select_page_only_entity_ids(links, pages, include_retracted=False) == {"page-only"}


@pytest.mark.asyncio
async def test_retraction_applies_reversible_markers_only_to_selected_rows():
    from src.pipeline.facebook_pages import _apply_restoration, _apply_retraction

    class Conn:
        def __init__(self):
            self.calls: list[tuple[str, tuple]] = []

        async def execute(self, sql, *args):
            self.calls.append((sql, args))
            return ""

    conn = Conn()

    await _apply_retraction(conn, ["link-id"], ["signal-id"])
    await _apply_restoration(conn, ["link-id"], ["signal-id"])

    assert len(conn.calls) == 4
    retract_sql = [sql for sql, _args in conn.calls[:2]]
    restore_sql = [sql for sql, _args in conn.calls[2:]]
    assert any("UPDATE entity_platform_links" in sql and "retracted_at = NOW()" in sql for sql in retract_sql)
    assert any("UPDATE identity_signals" in sql and "'retracted_at'" in sql and "'retraction_reason'" in sql for sql in retract_sql)
    assert any("UPDATE entity_platform_links" in sql and "retracted_at = NULL" in sql for sql in restore_sql)
    assert any("UPDATE identity_signals" in sql and "- 'retracted_at'" in sql and "- 'retraction_reason'" in sql for sql in restore_sql)
    assert sum(args[0] == ["link-id"] for _sql, args in conn.calls) == 2
    assert sum(args[0] == ["signal-id"] for _sql, args in conn.calls) == 2
