"""T00: recon_bridge scoped resolution (platform_id precedence, ambiguity)."""

import pytest

from src.pipeline import recon_bridge


class FakeConn:
    def __init__(self, by_platform_id=(), by_username=()):
        self.by_platform_id = list(by_platform_id)
        self.by_username = list(by_username)
        self.queries = []

    async def fetch(self, query, *args):
        self.queries.append((query, args))
        if "platform_id = $2" in query:
            return [{"entity_id": e} for e in self.by_platform_id]
        return [{"entity_id": e} for e in self.by_username]


def test_scope_identity_from_scope_json_dict():
    row = {"scope_json": {"platform": "instagram", "platform_user_id": 42}}
    assert recon_bridge._scope_identity(row) == ("instagram", "42")


def test_scope_identity_from_scope_json_string():
    row = {"scope_json": '{"platform": "telegram", "platform_user_id": "7"}'}
    assert recon_bridge._scope_identity(row) == ("telegram", "7")


def test_scope_identity_falls_back_to_raw_json():
    row = {"scope_json": None, "raw_json": {"platform": "x", "platform_id": "9"}}
    assert recon_bridge._scope_identity(row) == ("x", "9")


def test_scope_identity_missing():
    assert recon_bridge._scope_identity({"scope_json": "not-json"}) == (None, None)
    assert recon_bridge._scope_identity({}) == (None, None)


@pytest.mark.asyncio
async def test_resolve_entity_ambiguous_username_returns_none():
    conn = FakeConn(by_username=["e1", "e2"])
    assert await recon_bridge._resolve_entity(conn, "dup") is None


@pytest.mark.asyncio
async def test_resolve_entity_unique_username():
    conn = FakeConn(by_username=["e1"])
    assert await recon_bridge._resolve_entity(conn, "solo") == "e1"


@pytest.mark.asyncio
async def test_platform_id_precedence_skips_username_lookup():
    conn = FakeConn(by_platform_id=["e9"], by_username=["other"])
    entity_id, method = await recon_bridge._resolve_scoped(conn, "whoever", "instagram", "42")
    assert (entity_id, method) == ("e9", "platform_id")
    assert len(conn.queries) == 1
    assert "retracted_at IS NULL" in conn.queries[0][0]


@pytest.mark.asyncio
async def test_platform_id_ambiguous_emits_nothing():
    conn = FakeConn(by_platform_id=["e1", "e2"], by_username=["e3"])
    entity_id, method = await recon_bridge._resolve_scoped(conn, "whoever", "instagram", "42")
    assert (entity_id, method) == (None, "ambiguous")
    assert len(conn.queries) == 1  # no username fallback after ambiguity


@pytest.mark.asyncio
async def test_platform_id_miss_falls_back_to_username():
    conn = FakeConn(by_platform_id=[], by_username=["e5"])
    entity_id, method = await recon_bridge._resolve_scoped(conn, "solo", "instagram", "42")
    assert (entity_id, method) == ("e5", "username")


@pytest.mark.asyncio
async def test_no_scope_uses_username_only():
    conn = FakeConn(by_username=["e5"])
    entity_id, method = await recon_bridge._resolve_scoped(conn, "solo", None, None)
    assert (entity_id, method) == ("e5", "username")
    assert len(conn.queries) == 1
