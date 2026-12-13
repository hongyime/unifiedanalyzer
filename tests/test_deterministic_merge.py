"""One exact-handle rule for every platform pair (IG<->Threads included)."""
from __future__ import annotations

from src.pipeline.deterministic_merge import normalize_handle, plan_exact_handle_groups


def _link(entity, source, username):
    return {"entity_id": entity, "source": source, "platform_username": username, "retracted_at": None}


def test_all_platform_exact_handles_plan_together():
    links = [
        _link("e1", "instagram", "Alice.Smith"),
        _link("e2", "threads", "alicesmith"),
        _link("e3", "telegram", "ALICE_SMIT99"),
        _link("e4", "x", "20202021"),
        _link("e5", "youtube", "20202021"),
        _link("e6", "telegram", "ab"),
        _link("e7", "x", "ab"),
    ]
    # digits kept: ALICE_SMIT99 != alicesmith; numeric-only and short handles excluded.
    planned = plan_exact_handle_groups(links)
    assert [g["handle"] for g in planned] == ["alicesmith"]
    assert planned[0]["entity_ids"] == ["e1", "e2"]


def test_common_handle_over_ten_entities_is_not_planned():
    links = [_link(f"e{i}", "telegram" if i % 2 else "x", "commonhandle") for i in range(11)]
    assert plan_exact_handle_groups(links) == []


def test_normalize_handle_keeps_digits_strips_punctuation():
    assert normalize_handle("Alice.Smith_99") == "alicesmith99"
    assert normalize_handle("20202021") == "20202021"
