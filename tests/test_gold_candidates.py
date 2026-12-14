"""SPEC-16: gold/silver split logic for scripts/build_gold_candidates.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "build_gold_candidates",
    Path(__file__).resolve().parents[1] / "scripts" / "build_gold_candidates.py",
)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def _row(a, b, label, source):
    return {
        "entity_a": a,
        "entity_b": b,
        "features": '{"email_match": 1}',
        "label": str(label),
        "source": source,
        "created_at": "2026-12-13T00:00:00+00:00",
    }


def test_human_pair_wins_over_auto_rows_and_dedupes_reversed():
    rows = [
        _row("b", "a", 1, "auto_positive_v1"),
        _row("a", "b", 1, "dashboard_merge"),
        _row("a", "b", 1, "dashboard_merge"),
        _row("c", "d", 0, "dashboard_dismiss"),
        _row("e", "f", 1, "auto_positive_v1"),
    ]
    gold, silver = mod.split_pairs(rows)
    assert [(p["entity_a"], p["entity_b"], p["label"]) for p in gold] == [
        ("a", "b", 1),
        ("c", "d", 0),
    ]
    assert [(p["entity_a"], p["entity_b"]) for p in silver] == [("e", "f")]


def test_bad_rows_skipped_and_features_parsed():
    rows = [
        {"entity_a": "x", "entity_b": "y", "features": "not-json", "label": "1",
         "source": "dashboard_merge", "created_at": ""},
        {"entity_a": "x", "label": "1", "source": "dashboard_merge"},
    ]
    gold, silver = mod.split_pairs(rows)
    assert len(gold) == 1
    assert gold[0]["features"] == {}
    assert silver == []
