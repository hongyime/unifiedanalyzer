"""Regression: Phase-4 name merge clears merged candidates; later pairs skip."""

from src.pipeline.entity_resolver import (
    EntityCandidate,
    PlatformProfile,
    SignalMatch,
    _merge_singleton_candidates_by_name,
)


def _cand(source, pid, name, with_signal=False):
    cand = EntityCandidate(
        profiles=[PlatformProfile(source=source, platform_id=pid, username=pid, name=name)],
        signals=[],
    )
    if with_signal:
        cand.signals.append(SignalMatch(
            signal_type="email_match",
            source_platform=source,
            target_platform="instagram",
            source_record_id=pid,
            target_record_id="ig-1",
            value="a@example.com",
            confidence=90.0,
        ))
    return cand


def test_merged_candidate_skipped_in_later_pairs():
    a = _cand("instagram", "ig-1", "Jonathan Smith", with_signal=True)
    b = _cand("telegram", "tg-1", "Jonathan Smith")
    c = _cand("youtube", "yt-1", "Jonathan Smith")

    _merge_singleton_candidates_by_name([a, b, c])

    assert b.profiles == []  # merged away and cleared
    assert len(a.profiles) == 3  # absorbed both, no IndexError on cleared B
