"""SPEC-11 characterization: registry plans must reproduce the pre-refactor
run_incremental/run_full_resolution sequences exactly (AST-extracted
2026-12-14; both head sequences were identical, 17 + 53 phases)."""
from __future__ import annotations

import pytest

from src.pipeline.phase_registry import (
    MODES,
    PHASES,
    PhaseSpec,
    plan_names,
    validate_registry,
)

EXPECTED_HEAD = [
    "resolve_entities", "beeper_bridge", "ig_geo_entities",
    "facebook_author_entities", "strava_athlete_entities",
    "cross_source_signals", "timeline", "interactions",
    "account_proximity", "entity_event_ranges", "lexical_nlp",
    "language_id", "translation", "sentiment_emotion",
    "conversation_analytics", "alerts", "behavioral_profiles",
]

EXPECTED_SECONDARY = [
    "whatsapp_group_graph", "telegram_group_graph", "strava_patterns",
    "bio_nlp", "entity_enrichment", "shared_life_context", "graph_overlap",
    "bio_mention", "location_inference", "location_assertions",
    "content_fingerprint",
    "temporal_correlation", "contact_extraction", "route_similarity",
    "strava_segments", "telegram_locations", "airbnb_ingest",
    "bluesky_identity", "instagram_tagged_in", "deterministic_merge",
    "relationship_intelligence", "graph_analytics", "media_pdf_text",
    "media_office_text", "media_pdf_images", "media_video_frames",
    "media_exif", "media_phash", "media_ocr", "media_faces",
    "face_clustering", "drive_face_xref", "face_pair_knn",
    "face_associations", "social_face_link", "face_match_signals",
    "auto_label_seed", "content_embedding", "topical_similarity",
    "calibration_retrain", "identity_scoring", "phone_enrichment",
    "email_breach_check", "handle_fanout", "threads_from_ig",
    "identity_history", "epieos_probe", "bio_clustering",
    "gan_face_screening", "reverse_image_bridge", "email_recognition",
    "wmn_fanout", "calibration_watchdog", "geocode",
]


def test_incremental_plan_matches_characterization():
    assert plan_names("incremental") == EXPECTED_HEAD + EXPECTED_SECONDARY


def test_full_plan_matches_characterization():
    assert plan_names("full_resolution") == EXPECTED_HEAD + EXPECTED_SECONDARY


def test_registry_validates_clean():
    validate_registry()  # must not raise


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        plan_names("nightly")


def test_validator_rejects_duplicate_cycle_and_bad_specs():
    dup = (PhaseSpec("a"), PhaseSpec("a"))
    with pytest.raises(ValueError, match="duplicate"):
        validate_registry(dup)
    cyclic = (PhaseSpec("a", depends_on=("b",)), PhaseSpec("b", depends_on=("a",)))
    with pytest.raises(ValueError):
        validate_registry(cyclic)
    with pytest.raises(ValueError):
        validate_registry((PhaseSpec("a", timeout_s=0),))
    with pytest.raises(ValueError):
        validate_registry((PhaseSpec("a", resource_class="gpu"),))
    with pytest.raises(ValueError):
        validate_registry((PhaseSpec("a", modes=frozenset({"nightly"})),))


def test_mode_only_phase_appears_only_in_its_mode():
    fixture = (
        PhaseSpec("both_a"),
        PhaseSpec("full_only", modes=frozenset({"full_resolution"})),
        PhaseSpec("both_b", depends_on=("full_only",)),
    )
    assert plan_names("incremental", fixture) == ["both_a", "both_b"]
    assert plan_names("full_resolution", fixture) == ["both_a", "full_only", "both_b"]
    validate_registry(fixture)


def test_timeout_defaults_carried_by_specs():
    by_name = {p.name: p for p in PHASES}
    assert by_name["timeline"].timeout_s == 3600
    assert by_name["media_pdf_images"].timeout_s == 600
    assert by_name["resolve_entities"].timeout_s == 3600
    assert by_name["telegram_group_graph"].timeout_s == 1200
    assert by_name["whatsapp_group_graph"].timeout_s == 1200
    assert by_name["media_phash"].timeout_s == 1200
    assert by_name["relationship_intelligence"].timeout_s == 3600
    assert by_name["content_embedding"].timeout_s == 3600
    assert by_name["graph_analytics"].timeout_s == 3600
    assert by_name["temporal_correlation"].timeout_s == 3600
    assert by_name["lexical_nlp"].resource_class == "cpu"
    assert by_name["timeline"].resource_class == "collector_db"
    assert set(MODES) == {"incremental", "full_resolution"}
