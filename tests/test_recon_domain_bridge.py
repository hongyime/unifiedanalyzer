from __future__ import annotations

import pytest

from src.pipeline.recon_bridge import (
    DOMAIN_OBSERVATION_TYPES,
    normalize_domain,
    resolve_domain_entity,
)


def test_normalize_domain_accepts_urls_hosts_and_bare_names():
    assert normalize_domain("HTTPS://www.Example.COM/path?q=1") == "example.com"
    assert normalize_domain("Sub.Example.com:8443") == "sub.example.com"
    assert normalize_domain("example.com.") == "example.com"
    assert normalize_domain("not a domain") is None
    assert normalize_domain("localhost") is None
    assert normalize_domain("127.0.0.1") is None


def test_domain_observation_types_are_bounded_name_like_only():
    assert DOMAIN_OBSERVATION_TYPES == (
        "INTERNET_NAME",
        "Internet Name",
        "Domain Name",
        "Domain Name (Parent)",
        "Internet Name - Unresolved",
    )


class _Conn:
    def __init__(self, rows):
        self.rows = rows
        self.query = ""
        self.args = ()

    async def fetch(self, query, *args):
        self.query = query
        self.args = args
        return self.rows


@pytest.mark.asyncio
async def test_domain_entity_resolution_requires_unique_normalized_match():
    conn = _Conn([
        {"entity_id": "entity-1"},
    ])

    result = await resolve_domain_entity(conn, "https://www.example.com/profile")

    assert result == "entity-1"
    assert "lower(platform_username)" in conn.query
    assert "lower(platform_name)" in conn.query
    assert conn.args == ("example.com",)


@pytest.mark.asyncio
async def test_domain_entity_resolution_rejects_ambiguous_matches():
    conn = _Conn([
        {"entity_id": "entity-1"},
        {"entity_id": "entity-2"},
    ])

    assert await resolve_domain_entity(conn, "example.com") is None
