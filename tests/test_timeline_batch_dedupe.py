"""Regression: intra-batch duplicate (source,event_type,record_id) rows with
differing occurred_at aborted the facebook timeline source every run
(legacy 3-col unique fires where the 4-col ON CONFLICT arbiter cannot).
_dedupe_batch keeps the first occurrence per 3-col key."""
from __future__ import annotations

from datetime import datetime, timezone

from src.pipeline.timeline_builder import _dedupe_batch, _exclude_existing_keys


def _row(record_id, occurred_at, title="t"):
    return (None, "facebook", "CONTENT_PUBLISHED", record_id, occurred_at, title, "{}")


def test_dedupes_same_key_different_occurred_at_keeps_first():
    t1 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 2, tzinfo=timezone.utc)
    batch = [_row("post1", t1, "first"), _row("post1", t2, "second"), _row("post2", t1)]
    out = _dedupe_batch(batch)
    assert [r[3] for r in out] == ["post1", "post2"]
    assert out[0][5] == "first"


def test_no_duplicates_passthrough_and_empty():
    batch = [_row("a", datetime(2026, 12, 1, tzinfo=timezone.utc))]
    assert _dedupe_batch(batch) == batch
    assert _dedupe_batch([]) == []


def test_exclude_existing_keys():
    t1 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 2, tzinfo=timezone.utc)
    batch = [_row("post1", t2), _row("post2", t1)]
    existing = {("facebook", "CONTENT_PUBLISHED", "post1")}
    assert _exclude_existing_keys(batch, existing) == [_row("post2", t1)]
    assert _exclude_existing_keys(batch, set()) == batch
