# UnifiedAnalyzer overview

Personal OSINT analysis engine. It reads the multi-platform firehose collected
by the sibling `unifiedcollector` system and turns it into resolved
identities: which accounts across platforms belong to the same real person
(an `entity`), a unified cross-platform timeline, behavioral/location
profiles, indexed faces, and alerts. This is the condensed replacement for
the former `media_analysis_plan.md`, `storage_drive_plan.md`, and
`facetracker_merge_plan.md` documents (removed; their content is summarized
here and in the README).

## Processes (docker/docker-compose.yml)

| Service | Command | Role | RAM cap |
|---|---|---|---|
| analyzer | `python -m src.main serve` | FastAPI API + React dashboard, port 8002 | 512m |
| scheduler | `python -m src.main scheduler` | Analysis pipeline loop: incremental (~2h) + full_resolution (~12h) | 1536m / 2 cpu |
| face_worker | `python -m src.face_worker loop` | InsightFace detections/indexing over collector + drive media | 768m / 2 cpu |

`stream-alerts` (`python -m src.main stream-alerts`) is an optional
near-real-time alert worker (128m). All services share one Postgres 16 +
pgvector database for analyzer data and read collector tables from the
collector database. Schema applies idempotently; force with
`python -m src.main schema`.

## Pipeline (src/pipeline/incremental_runner.py)

Each run executes named phases with per-phase timeouts, heartbeat, and
`run_phase_status` coverage rows; phases are non-fatal individually and a
repeated-failure alert fires after 3 consecutive failures. Order (incremental;
full_resolution mirrors it with a full timeline rescan, github skipped by
default via `FULL_REBUILD_SKIP_SOURCES`):

1. Entity resolvers: `resolve_entities`, beeper bridge, IG/Facebook/Strava/
   Bluesky/Airbnb identity minting, cross-source signals.
2. Timeline build + interaction graph + account proximity + entity ranges.
3. Text/language/sentiment/conversation features; alerts; behavioral profiles.
4. Secondary phases: bio/contact/content signals, location inference,
   media analysis (EXIF/OCR/pHash/PDF/office/video), face clustering +
   drive cross-references, embeddings/topical similarity, identity scoring,
   enrichment fanouts (gated), calibration retrain, geocode.

## Identity model

Phases emit typed weak `identity_signals`; `identity_scorer` fuses them into
a same-person probability per entity pair (noisy-OR by default, optional
logistic calibration via `identity_calibration.py` once ~200 human-labeled
pairs exist). Deterministic rules bypass the queue: exact cross-platform
handle convergence and Instagram→Threads auto-merge (Meta guarantee).
Facebook Pages (`is_person=false`) are never minted as people. Human
decisions arrive via the dashboard review queue and the Telegram merge bot;
labels land in `identity_labels` (see `src/eval/gold/`).

## Media and faces

Phase-6 media analysis (`media_analysis.py`, tiers in
`media_analysis_tier1.py`/`media_common.py`) extracts EXIF, OCR (tesseract
subprocess), perceptual hash, PDF/office text, PDF page images, and video
frames, fairly round-robin across sources. The face engine (vendored
facetracker under `src/face/`, entrypoint `src/face_worker.py`) detects and
indexes faces with InsightFace + FAISS into the `facetracker` schema;
`face_clustering.py` proposes clusters (HDBSCAN). Face ingestion covers
collector media only (drive scanning was removed; archival indexed paths
may remain in the DB without mounts).

## Storage layout

Derived artifacts (face crops/indexes, ONNX models, PDF/video frames,
calibration model) live under `MEDIA_DERIVED_PATH` (prod:
`/media/seagatefatgreenNADD046Gunified/unifiedanalyzer/media_derived`).
Collector source media is read-only. Nothing growing is written to the
system disk. Database backups use `python -m src.main backup-db`.

## Operations

- Readiness: `GET /api/production/readiness` (global wall-clock budget,
  per-check evidence). Health: `GET /api/health`.
- Data quality: `/api/data-quality/ledger` compares raw collector counts
  against analyzer evidence per source.
- Eval: `python -m src.main eval` runs `src/eval/` tasks; seed sets in
  `src/eval/seed_sets.json`, identity gold candidates in `src/eval/gold/`.
- Collector contract: `docs/collector-contract.md` (56 tables) is the
  cross-repo interface; `collector_contract.py` validates it.
- Supabase export: compact normalized indicators only (direct-DB writer,
  no raw mirror) via `indicator_export.py`; treat quota errors as external.

## Development

`make test` (fast, DB tests skip), `make test-db` (disposable Postgres via
`docker/docker-compose.test.yml`), `make lint`. Isolated dev stack:
`compose.dev.yaml` (see README "Isolated container development").
