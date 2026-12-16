"""SPEC-11: single declarative registry of pipeline phases.

Before this module, run_incremental and run_full_resolution each carried a
hand-duplicated ~17-call head sequence (proven identical by AST extraction
2026-12-14), and _secondary_phases() returned a separate 53-entry list.
The registry is the one source for: phase order, per-mode eligibility,
resource class, and per-phase timeout defaults. Execution callables stay in
incremental_runner (they capture mode-specific arguments); the registry
owns the plan shape and validates it.
"""
from __future__ import annotations

from dataclasses import dataclass

MODES = frozenset({"incremental", "full_resolution"})
RESOURCE_CLASSES = frozenset(
    {"db", "collector_db", "cpu", "vector", "media_io", "notification", "geocode"}
)

# Moved verbatim from incremental_runner._PHASE_RESOURCE_CLASSES (back-compat
# alias kept there). Includes collector_priority_hints, which is staged by the
# scheduler outside _run_phase but still classified here.
PHASE_RESOURCE_CLASSES: dict[str, str] = {
    "resolve_entities": "db",
    "beeper_bridge": "collector_db",
    "ig_geo_entities": "collector_db",
    "facebook_author_entities": "collector_db",
    "strava_athlete_entities": "collector_db",
    "cross_source_signals": "collector_db",
    "timeline": "collector_db",
    "interactions": "collector_db",
    "account_proximity": "db",
    "entity_event_ranges": "db",
    "lexical_nlp": "cpu",
    "language_id": "cpu",
    "translation": "cpu",
    "alerts": "db",
    "behavioral_profiles": "db",
    "whatsapp_group_graph": "collector_db",
    "telegram_group_graph": "collector_db",
    "strava_patterns": "collector_db",
    "bio_nlp": "collector_db",
    "entity_enrichment": "cpu",
    "shared_life_context": "db",
    "graph_analytics": "cpu",
    "graph_overlap": "db",
    "bio_mention": "db",
    "location_inference": "collector_db",
    "location_assertions": "db",
    "content_fingerprint": "cpu",
    "temporal_correlation": "db",
    "contact_extraction": "cpu",
    "route_similarity": "collector_db",
    "strava_segments": "collector_db",
    "telegram_locations": "collector_db",
    "airbnb_ingest": "collector_db",
    "bluesky_identity": "collector_db",
    "instagram_tagged_in": "collector_db",
    "deterministic_merge": "db",
    "relationship_intelligence": "db",
    "media_phash": "media_io",
    "media_exif": "media_io",
    "media_pdf_text": "media_io",
    "media_office_text": "media_io",
    "media_pdf_images": "media_io",
    "media_ocr": "media_io",
    "media_faces": "media_io",
    "media_video_frames": "media_io",
    "face_clustering": "vector",
    "drive_face_xref": "vector",
    "face_pair_knn": "vector",
    "face_associations": "vector",
    "social_face_link": "vector",
    "face_match_signals": "vector",
    "auto_label_seed": "db",
    "content_embedding": "vector",
    "topical_similarity": "vector",
    "identity_scoring": "db",
    "calibration_retrain": "cpu",
    "collector_priority_hints": "db",
    "phone_enrichment": "cpu",
    "email_breach_check": "notification",
    "handle_fanout": "notification",
    "threads_from_ig": "notification",
    "identity_history": "db",
    "epieos_probe": "notification",
    "bio_clustering": "db",
    "gan_face_screening": "cpu",
    "reverse_image_bridge": "notification",
    "email_recognition": "notification",
    "wmn_fanout": "notification",
    "calibration_watchdog": "db",
    "geocode": "geocode",
}

# Per-phase timeout defaults above the global cap (moved from
# incremental_runner._PHASE_TIMEOUT_DEFAULTS; env PHASE_TIMEOUT_<NAME> wins).
# resolve_entities: full-mode sync fuzzy stretches (Phases 3-4.5) run past the
# 600s global cap before Phase 5 persist; the cancellation only landed at the
# next await, so every full run recorded skipped/TimeoutError.
# telegram/whatsapp_group_graph: legitimately need ~570s at current data
# volume (14d ok-max 566s/574s) and clip at the 600s cap as data grows
# (skipped/TimeoutError 2x each); 1200s is 2x measured max, not a blank cheque.
# media_phash: same shape (14d ok-max 557s, clips at exactly 600s) -> 1200.
# relationship_intelligence/content_embedding/graph_analytics/
# temporal_correlation: never measured to completion in full mode (14d:
# graph/temporal 0 ok; skip deliveries 600-2656s past cap). 3600 is a probe
# tier like resolve/timeline: one full run at 3600 records the true
# duration in run_phase_status, then resize from that number.
PHASE_TIMEOUT_DEFAULTS: dict[str, int] = {"timeline": 3600, "media_pdf_images": 600, "resolve_entities": 3600, "telegram_group_graph": 1200, "whatsapp_group_graph": 1200, "media_phash": 1200, "relationship_intelligence": 3600, "content_embedding": 3600, "graph_analytics": 3600, "temporal_correlation": 3600}


@dataclass(frozen=True)
class PhaseSpec:
    name: str
    modes: frozenset[str] = MODES
    resource_class: str = "db"
    timeout_s: int | None = None
    depends_on: tuple[str, ...] = ()


def _spec(name: str, **kw) -> PhaseSpec:
    return PhaseSpec(
        name=name,
        resource_class=PHASE_RESOURCE_CLASSES.get(name, "db"),
        timeout_s=PHASE_TIMEOUT_DEFAULTS.get(name),
        **kw,
    )


HEAD_PHASE_NAMES: tuple[str, ...] = (
    "resolve_entities",
    "beeper_bridge",
    "ig_geo_entities",
    "facebook_author_entities",
    "strava_athlete_entities",
    "cross_source_signals",
    "timeline",
    "interactions",
    "account_proximity",
    "entity_event_ranges",
    "lexical_nlp",
    "language_id",
    "translation",
    "sentiment_emotion",
    "conversation_analytics",
    "alerts",
    "behavioral_profiles",
)

SECONDARY_PHASE_NAMES: tuple[str, ...] = (
    "whatsapp_group_graph",
    "telegram_group_graph",
    "strava_patterns",
    "bio_nlp",
    "entity_enrichment",
    "shared_life_context",
    "graph_overlap",
    "bio_mention",
    "location_inference",
    "location_assertions",
    "content_fingerprint",
    "temporal_correlation",
    "contact_extraction",
    "route_similarity",
    "strava_segments",
    "telegram_locations",
    "airbnb_ingest",
    "bluesky_identity",
    "instagram_tagged_in",
    "deterministic_merge",
    "relationship_intelligence",
    "graph_analytics",
    "media_pdf_text",
    "media_office_text",
    "media_pdf_images",
    "media_video_frames",
    "media_exif",
    "media_phash",
    "media_ocr",
    "media_faces",
    "face_clustering",
    "drive_face_xref",
    "face_pair_knn",
    "face_associations",
    "social_face_link",
    "face_match_signals",
    "auto_label_seed",
    "content_embedding",
    "topical_similarity",
    "calibration_retrain",
    "identity_scoring",
    "phone_enrichment",
    "email_breach_check",
    "handle_fanout",
    "threads_from_ig",
    "identity_history",
    "epieos_probe",
    "bio_clustering",
    "gan_face_screening",
    "reverse_image_bridge",
    "email_recognition",
    "wmn_fanout",
    "calibration_watchdog",
    "geocode",
)

# Documented hard orderings only (comments in incremental_runner); the tuple
# order above remains the execution order regardless.
_DEPENDS: dict[str, tuple[str, ...]] = {
    "shared_life_context": ("entity_enrichment",),
    "topical_similarity": ("content_embedding",),
    "identity_scoring": ("shared_life_context", "topical_similarity"),
    "drive_face_xref": ("face_clustering",),
    "face_pair_knn": ("drive_face_xref",),
    "social_face_link": ("face_associations",),
    "face_match_signals": ("face_associations", "social_face_link", "face_pair_knn"),
}

PHASES: tuple[PhaseSpec, ...] = tuple(
    _spec(name, depends_on=_DEPENDS.get(name, ()))
    for name in HEAD_PHASE_NAMES + SECONDARY_PHASE_NAMES
)


def plan_names(mode: str, phases: tuple[PhaseSpec, ...] = PHASES) -> list[str]:
    if mode not in MODES:
        raise ValueError(f"unknown run mode: {mode!r}")
    return [p.name for p in phases if mode in p.modes]


def validate_registry(phases: tuple[PhaseSpec, ...] = PHASES) -> None:
    """Raise ValueError on duplicate ids, unknown modes/deps, bad timeouts, cycles."""
    names = [p.name for p in phases]
    seen: set[str] = set()
    for p in phases:
        if p.name in seen:
            raise ValueError(f"duplicate phase id: {p.name}")
        seen.add(p.name)
        if not p.modes or not p.modes <= MODES:
            raise ValueError(f"phase {p.name}: modes must be a non-empty subset of {sorted(MODES)}")
        if p.resource_class not in RESOURCE_CLASSES:
            raise ValueError(f"phase {p.name}: unknown resource class {p.resource_class!r}")
        if p.timeout_s is not None and p.timeout_s <= 0:
            raise ValueError(f"phase {p.name}: timeout_s must be > 0")
        for dep in p.depends_on:
            if dep not in seen:
                raise ValueError(f"phase {p.name}: dependency {dep!r} is unknown or declared later")
    # Cycle check over the full graph (deps always point backwards by the
    # check above, so this also guards hand-built fixtures).
    WHITE, GREY, BLACK = 0, 1, 2
    color = {p.name: WHITE for p in phases}
    graph = {p.name: p.depends_on for p in phases}

    def visit(node: str) -> None:
        color[node] = GREY
        for dep in graph[node]:
            if dep not in color:
                raise ValueError(f"phase {node}: dependency {dep!r} is unknown or declared later")
            if color[dep] == GREY:
                raise ValueError(f"dependency cycle involving {node} -> {dep}")
            if color[dep] == WHITE:
                visit(dep)
        color[node] = BLACK

    for p in phases:
        if color[p.name] == WHITE:
            visit(p.name)
