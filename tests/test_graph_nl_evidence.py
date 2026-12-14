"""SPEC-07: graph-NL evidence envelope (bounded dossier refs)."""
from __future__ import annotations

from src.pipeline.graph_nl_query import build_evidence_envelope


def _ctx():
    return {
        "entity": {"id": "11111111-1111-1111-1111-111111111111"},
        "platforms": [
            {"platform": "instagram", "platform_user_id": "ig1", "username": "alice"},
            {"platform": "x", "platform_user_id": None, "username": "alice_x"},
        ],
        "edges": [
            {"from_id": "11111111-1111-1111-1111-111111111111",
             "to_id": "22222222-2222-2222-2222-222222222222",
             "relationship_type": "self_declared_link"},
            {"from_id": None, "to_id": "22222222-2222-2222-2222-222222222222",
             "relationship_type": "content_reuse"},
        ],
        "timeline": [
            {"source": "instagram", "event_type": "post", "occurred_at": "2026-12-01T00:00:00+00:00"},
            {"source": "instagram", "event_type": "post", "occurred_at": "2026-12-01T00:00:00+00:00"},
        ],
    }


def test_envelope_ids_counts_and_dedupe():
    env = build_evidence_envelope(_ctx())
    assert env["entity_id"] == "11111111-1111-1111-1111-111111111111"
    assert env["bounded"] is True
    assert env["counts"] == {"platforms": 2, "edges": 2, "timeline": 2}
    assert "entity:11111111-1111-1111-1111-111111111111" in env["evidence_ids"]
    assert "platform:instagram:ig1" in env["evidence_ids"]
    assert "platform:x:alice_x" in env["evidence_ids"]
    assert "edge:11111111-1111-1111-1111-111111111111->22222222-2222-2222-2222-222222222222:self_declared_link" in env["evidence_ids"]
    # duplicate timeline ref deduped; incomplete edge skipped
    assert len([e for e in env["evidence_ids"] if e.startswith("timeline:")]) == 1
    assert len([e for e in env["evidence_ids"] if e.startswith("edge:")]) == 1


def test_envelope_empty_context():
    env = build_evidence_envelope({"entity": None, "platforms": [], "edges": [], "timeline": []})
    assert env["entity_id"] is None
    assert env["evidence_ids"] == []
    assert env["counts"] == {"platforms": 0, "edges": 0, "timeline": 0}
