import pytest

from src.pipeline.bio_mention import BIO_SOURCES
from src.pipeline.bluesky_identity import build_bluesky_cache_artifacts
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


class _Conn:
    async def fetch(self, sql, *_args):
        if "FROM bluesky_profiles" in sql:
            return [{"did": "did:plc:abc", "username": "alice.bsky.social", "display_name": "Alice", "bio": "hi"}]
        return []


@pytest.mark.asyncio
async def test_bluesky_profiles_load_as_accounts(monkeypatch):
    monkeypatch.setattr("src.pipeline.entity_resolver.get_collector_pool", lambda: _Pool(_Conn()))

    by_username, no_username = await load_platform_profiles()

    profiles = [p for group in by_username.values() for p in group if p.source == "bluesky"]
    assert profiles
    assert profiles[0].platform_id == "did:plc:abc"
    assert profiles[0].username == "alice.bsky.social"


def test_bluesky_bio_source_is_registered():
    assert ("bluesky", "SELECT did AS pid, bio FROM bluesky_profiles WHERE bio IS NOT NULL AND bio != ''") in BIO_SOURCES


def test_cache_links_unknown_did_to_existing_handle_entity_and_signals_distinct_entities():
    cache = [
        {"did": "did:plc:new", "handle": "alice.bsky.social"},
        {"did": "did:plc:known", "handle": "bob.bsky.social"},
        {"did": "did:plc:same", "handle": "carol.bsky.social"},
    ]
    links, signals = build_bluesky_cache_artifacts(
        cache,
        {"did:plc:known": "bsky-entity", "did:plc:same": "same-entity"},
        {
            "alice.bsky.social": {"existing-entity"},
            "bob.bsky.social": {"existing-entity"},
            "carol.bsky.social": {"same-entity"},
        },
    )

    assert links == [("existing-entity", "did:plc:new", "alice.bsky.social")]
    assert len(signals) == 1
    assert signals[0][0] == "bsky-entity"
    assert signals[0][7] == "existing-entity"
    assert signals[0][1] == "username_exact"
