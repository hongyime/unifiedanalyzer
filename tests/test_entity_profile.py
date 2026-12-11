from __future__ import annotations

from datetime import datetime, timezone

import pytest

from src.pipeline.entity_profile import build_entity_profile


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
    def __init__(self, entity):
        self.entity = entity

    async def fetchrow(self, sql, *args):
        if sql.startswith("SELECT * FROM entities"):
            return self.entity
        if "behavioral_profiles" in sql:
            return None
        return None

    async def fetch(self, sql, *args):
        if "entity_platform_links" in sql:
            return [{
                "id": "link-1", "source": "facebook", "platform_id": "page-id",
                "platform_username": "SomePage", "platform_name": "Some Page",
                "confidence": 0.9, "link_method": "x", "is_confirmed": False,
                "retracted_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
                "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
            }]
        if "entity_faces" in sql:
            return []
        if "location_evidence" in sql:
            return []
        if "timeline_text_features" in sql:
            return []
        if "entity_relationships" in sql:
            return []
        if "identity_signals" in sql:
            return []
        if "timeline_events" in sql:
            return []
        return []


@pytest.mark.asyncio
async def test_profile_missing_entity_returns_none(monkeypatch):
    monkeypatch.setattr("src.pipeline.entity_profile.get_analyzer_pool", lambda: _Pool(_Conn(None)))
    assert await build_entity_profile("00000000-0000-0000-0000-000000000001") is None


@pytest.mark.asyncio
async def test_profile_labels_retracted_facebook_page_and_empty_layers(monkeypatch):
    entity = {
        "id": "00000000-0000-0000-0000-000000000001",
        "tier": "primary",
        "canonical_name": "Alice",
        "confidence_score": 0.8,
        "signal_count": 3,
        "last_seen_at": None,
        "primary_timezone": "Asia/Singapore",
        "primary_face_id": None,
        "metadata": {},
        "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }
    monkeypatch.setattr("src.pipeline.entity_profile.get_analyzer_pool", lambda: _Pool(_Conn(entity)))

    class CollectorPool:
        def acquire(self):
            return _Acquire(self)

        async def fetch(self, sql, *args):
            return [{"pid": "page-id", "username": "somepage"}]

    monkeypatch.setattr("src.pipeline.entity_profile.get_collector_pool", lambda: CollectorPool())

    async def fake_rep(_conn, _ids):
        return {}

    monkeypatch.setattr("src.pipeline.entity_profile.representative_faces", fake_rep)

    profile = await build_entity_profile(str(entity["id"]))

    assert profile is not None
    link = profile["identity"]["data"]["links"][0]
    assert link["account_kind"] == "page"
    assert link["active"] is False
    assert profile["sentiment_language"]["data"]["insufficient_data"] is True
    assert profile["faces"]["count"] == 0
    assert "provenance" not in profile["identity"]
    assert profile["identity"]["source_tables"] == ["entities", "entity_platform_links"]
