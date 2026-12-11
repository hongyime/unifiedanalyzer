from datetime import datetime, timedelta, timezone

from src.pipeline.strava_segments import parse_latlng, shared_segment_signals


def _at(minutes: int) -> datetime:
    return datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes)


def test_parse_latlng_accepts_text_and_pair():
    assert parse_latlng("1.25, 103.5") == (1.25, 103.5)
    assert parse_latlng([1.25, 103.5]) == (1.25, 103.5)
    assert parse_latlng("bad") is None


def test_shared_segment_requires_repeated_overlapping_efforts():
    efforts = [
        {"entity_id": "a", "segment_id": "s1", "segment_name": "Hill", "start_at": _at(0), "end_at": _at(10)},
        {"entity_id": "b", "segment_id": "s1", "segment_name": "Hill", "start_at": _at(5), "end_at": _at(15)},
        {"entity_id": "a", "segment_id": "s1", "segment_name": "Hill", "start_at": _at(20), "end_at": _at(30)},
        {"entity_id": "b", "segment_id": "s1", "segment_name": "Hill", "start_at": _at(25), "end_at": _at(35)},
        {"entity_id": "c", "segment_id": "s1", "segment_name": "Hill", "start_at": _at(100), "end_at": _at(110)},
    ]

    signals = shared_segment_signals(efforts)

    assert len(signals) == 1
    signal = signals[0]
    assert signal[0] == "a"
    assert signal[1] == "shared_segment"
    assert signal[7] == "b"
    assert signal[8] == "Hill"


def test_shared_segment_ignores_single_overlap_and_same_entity():
    efforts = [
        {"entity_id": "a", "segment_id": "s1", "start_at": _at(0), "end_at": _at(10)},
        {"entity_id": "b", "segment_id": "s1", "start_at": _at(5), "end_at": _at(15)},
        {"entity_id": "a", "segment_id": "s1", "start_at": _at(20), "end_at": _at(30)},
    ]

    assert shared_segment_signals(efforts) == []
