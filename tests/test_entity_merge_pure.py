"""Pure tests for the scheduler auto-merge gate (src.pipeline.entity_merge)."""
from __future__ import annotations

from src.pipeline.entity_merge import _names_compatible, _score_percent, auto_merge_eligible


def _sig(kind: str) -> dict:
    return {"type": kind, "confidence": 0.98}


class TestScorePercent:
    def test_fraction_normalized(self):
        assert _score_percent(0.98) == 98.0

    def test_percent_kept(self):
        assert _score_percent(97) == 97.0

    def test_none(self):
        assert _score_percent(None) is None


class TestNamesCompatible:
    def test_identical_names(self):
        assert _names_compatible("Jason Teh", "Jason Teh") is True

    def test_contact_emoji_ignored(self):
        assert _names_compatible("Jasmine Seah 🍤", "Jasmine Seah") is True

    def test_disjoint_names_contradict(self):
        assert _names_compatible("John Tan", "Mary Lim") is False

    def test_missing_name_is_not_a_contradiction(self):
        assert _names_compatible("", "Mary Lim") is True


class TestAutoMergeEligible:
    def test_verified_signal_high_score_compatible_name(self):
        assert auto_merge_eligible("Jason Teh", "Jason Teh 🍤", [_sig("whatsapp_phone")], 1.0, True)

    def test_requires_verified_signal(self):
        assert not auto_merge_eligible("Jason Teh", "Jason Teh", [_sig("real_name_fuzzy")], 1.0, True)

    def test_requires_cross_platform(self):
        assert not auto_merge_eligible("Jason Teh", "Jason Teh", [_sig("whatsapp_phone")], 1.0, False)

    def test_requires_high_score(self):
        assert not auto_merge_eligible("Jason Teh", "Jason Teh", [_sig("whatsapp_phone")], 0.80, True)

    def test_name_contradiction_blocks_shared_phone(self):
        assert not auto_merge_eligible("John Tan", "Mary Lim", [_sig("whatsapp_phone")], 1.0, True)

    def test_missing_score_blocks(self):
        assert not auto_merge_eligible("Jason Teh", "Jason Teh", [_sig("whatsapp_phone")], None, True)

    def test_string_signal_names_supported(self):
        assert auto_merge_eligible("Jason Teh", "Jason Teh", ["whatsapp_phone"], 0.99, True)
