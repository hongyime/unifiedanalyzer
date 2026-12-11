from datetime import datetime, timezone

from src.pipeline.telegram_locations import location_evidence_item, location_metadata


def _row(**overrides):
    row = {
        "id": "loc-1",
        "platform_message_id": "123:456",
        "chat_id": "chat-1",
        "latitude": 1.3,
        "longitude": 103.8,
        "is_live": True,
        "venue_title": "Cafe",
        "venue_address": "1 Way",
        "platform_created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
        "collected_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
    }
    row.update(overrides)
    return row


def test_live_telegram_location_weights_higher_and_keeps_chat_and_message():
    item = location_evidence_item(_row(), "entity-1")

    assert item is not None
    assert item["source"] == "telegram"
    assert item["evidence_type"] == "gps"
    assert item["confidence"] == 0.95
    assert item["payload"]["chat_id"] == "chat-1"
    assert item["payload"]["platform_message_id"] == "123:456"


def test_venue_only_telegram_location_is_named_evidence():
    item = location_evidence_item(_row(latitude=None, longitude=None, is_live=False), "entity-1")

    assert item is not None
    assert item["evidence_type"] == "venue_tag"
    assert item["label"] == "Cafe"
    assert location_metadata(_row())["chat_id"] == "chat-1"
