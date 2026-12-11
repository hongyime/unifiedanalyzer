# Spec: Media PDF optimization + fused entity profile (Option C)

Date: 2026-12-11. Author: Opencode (Muse). Status: DRAFT — awaiting Bryan approval.
Repo state: no repo-root SPEC.md governed by the `spec` skill; this is a new dated spec under `.agents/`.

## Problem

1. **Full runs take hours and `media_pdf_images` looks stuck.** In the 2026-12-11 full run, `media_office_text` finished 04:53 UTC and `media_pdf_images` ran ~53 min before timeout/skip at 05:46 UTC. Heartbeat (60s loop in `incremental_runner._heartbeat_loop`) starved because PDF open/page iteration happens on the event-loop thread while writes go to an 8-worker thread pool; the files land on slow exFAT derived storage (`PDF_IMAGE_DIR`). Evidence: threads in `exfat_get_block`/`path_openat` on `/app/media_derived/pdf_images/...` and a collector PDF; scheduler at ~94% of its 1.5 GB cap; no active Postgres query. Operators cannot distinguish “working hard on I/O” from “hung”, and one giant PDF can monopolize the phase.
2. **Analyst knowledge is fragmented.** Faces, geography, behavior, sentiment, relationships, accounts, and evidence already exist in separate tables/endpoints, but opening one person requires hopping across tabs/APIs: `GET /entities/{id}` (links/signals/proximity/faces only), behavior/profile endpoints, timeline/map/media tabs, graph, search. There is no single curated “fused profile” read model with per-section provenance/confidence/freshness.

## Goal

Observable end state:

- **Media:** `extract_pdf_images` makes bounded, resumable progress: per-PDF page/image caps, periodic progress logs with per-PDF timing, heartbeat stays fresh during the phase, a runaway PDF cannot monopolize the phase timeout, and duplicate work is avoided by SHA/marker checks before opening files. Full-run wall time for this phase drops and is measurable in `run_phase_status`.
- **Profile:** `GET /api/entities/{entity_id}/profile` returns one deterministic fused dossier per entity (identity/accounts, faces, geography, behavior, sentiment/language, relationships, evidence/signals, recent timeline/media pointers, provenance footer), and the EntityDetail UI renders it as a default “Profile” tab. Empty/missing layers return explicit empty sections, never fabricated claims.

## Entity vs fused profile (the key distinction)

| | **Entity** (today) | **Fused profile** (proposed) |
|---|---|---|
| What it is | The identity-resolution unit: one row in `entities` + its `entity_platform_links`. “These accounts are believed to be one person.” | A read-only analyst view assembled from that entity **plus everything derived about it**. |
| Source of truth | `entities` (`tier`, `canonical_name`, `confidence_score`, `signal_count`, `primary_timezone`, `metadata`, `primary_face_id`) + `entity_platform_links` (`source`, `platform_id/username/name`, `confidence`, `link_method`, `is_confirmed`, `retracted_at`). | Joins across `behavioral_profiles`, `location_evidence`, `entity_relationships`, `entity_faces`/`facetracker.*`, `timeline_text_features` (sentiment/emotion/language), `identity_signals`, `timeline_events`, `media_analysis`, `account_proximity`. |
| Changes when | Resolver merges/splits/links accounts. | Any upstream layer recomputes (behavior, location, sentiment, faces, relationships). |
| Example | “Entity E = IG @alice + Telegram 123 + Strava 999.” | “E, probably Alice, home Singapore (0.8, from 41 GPS points), posts 21:00–01:00 SGT, sentiment mostly neutral/positive over 1,204 texts, primary face cluster C12 (3 photos), strongest ties to F and G, last seen near … via Telegram live location …” |
| Failure mode if wrong | False merge/split of accounts. | Misleading summary if provenance/confidence hidden — hence mandatory per-section source/confidence/as-of. |

Rule: **the profile never outranks the entity.** If the dossier and the raw links disagree, links/truth tables win and the UI must say so.

## Non-Goals

- No new collector collection (no Bluesky posts, no Instagram `tagged_in` payload, no Facebook Page re-ingest).
- No new identity scoring weights or merge policy changes in this work.
- No LLM-generated claims by default; NL summary remains optional and subordinate to the deterministic dossier.
- No schema migration for a materialized profile snapshot in v1 (read-time aggregation first; snapshot table is a follow-up only if latency proves it necessary).
- No Supabase changes. No raises to the scheduler memory cap. No collector writes. No deletion of existing derived media.

## Design

### A. Media PDF optimization (6 steps, in order)

Current owner: `src/pipeline/media_analysis.py::extract_pdf_images` (line ~825). Batch size `MEDIA_PDF_IMAGE_BATCH_SIZE` (default 50) from `incremental_runner` phase `media_pdf_images`; write pool `_PDF_WRITE_WORKERS` (default 8).

1. **Measurement first.** Add structured per-PDF stats + progress logs: `{pdf_id, pages, images_seen, images_written, bytes_written, seconds, write_seconds}`; phase result gains `pdfs_processed`, `images_extracted`, `slowest_pdf_seconds`, `timed_out_pdfs`. Verify with `run_phase_status.duration_ms`. *Files: `src/pipeline/media_analysis.py`, `tests/test_media_pdf_images.py` (new).*
2. **Per-PDF budget + resumable caps.** Env `MEDIA_PDF_MAX_PAGES_PER_RUN` (default e.g. 500) and `MEDIA_PDF_MAX_IMAGES_PER_PDF` (default e.g. 200). When capped, do **not** write the done-marker; record partial progress in marker `result_json` (`partial: true, next_page: N`) so the next run resumes instead of restarting or falsely completing. *Files: `media_analysis.py`, `media_common.py` (fetch/done logic if needed), tests.*
3. **Off-loop execution.** Move `fitz.open` + page iteration + `extract_image` into `asyncio.to_thread` (or a bounded `ProcessPoolExecutor` if thread cancellation proves necessary after step 1 measurements). Writes stay pooled. Heartbeat must keep firing; add a test that heartbeat advances during a slow fake extraction. *Files: `media_analysis.py`; only touch `incremental_runner.py` if a dedicated process pool is adopted.*
4. **Real phase timeout.** Dedicated default in `_PHASE_TIMEOUT_DEFAULTS`: `media_pdf_images` (env `PHASE_TIMEOUT_MEDIA_PDF_IMAGES`, default 600) enforced around the off-loop worker so timeout cancels work instead of waiting for thread drains. *Files: `incremental_runner.py`.*
5. **Dedup before open.** Skip PDFs whose `media_items.sha256` already has a complete `pdf_embedded_image` marker/image set; check derived rows exist for the claimed count. *Files: `media_analysis.py`, `media_common.py`.*
6. **Storage tuning only if data says so.** If step-1 timings still show write latency dominating (>70% wall), evaluate: fewer/larger writes (per-PDF bundle), local NVMe staging + async copy to derived dir, or raising `MEDIA_PDF_WRITE_WORKERS` with measurement. No placement change without before/after numbers. *Files: `media_analysis.py` (+ compose/env docs only if a new dir is introduced).*

Tradeoffs considered: (a) bumping the phase timeout alone — rejected, hides the problem and still starves heartbeat; (b) raising workers blindly — rejected, exFAT contention can worsen; (c) skipping PDF images entirely — rejected, they feed phash/OCR/face downstream value.

### B. Fused profile read model

New read endpoint aggregating existing tables; no new analysis compute in v1.

- **API:** `GET /api/entities/{entity_id}/profile` in `src/api/routes/entities.py` (beside `get_entity` / `nl-summary`), reusing `require_uuid`, pool patterns, and `representative_faces`/`face_crop_url`.
- **Sections (each: `{data, confidence?, source_tables, computed_at?, count}`):**
  1. `identity`: entity row + active/retracted links (retracted shown, never silently dropped; Facebook Pages labeled as Pages via `facebook_pages` matching, not as people).
  2. `faces`: primary face + `entity_faces` links, cluster IDs/counts, contested warning from face audit data where available.
  3. `geography`: `location_evidence` grouped by `evidence_type/source` (latest + frequent), `behavioral_profiles.inferred_home/timezone` with confidence.
  4. `behavior`: `behavioral_profiles` (hour/DOW distributions, interval, totals) + silence/alert pointers.
  5. `sentiment_language`: aggregates over `timeline_text_features` (`sentiment_label`, `nrc_emotions`, language when present) with denominators; empty denominator → explicit `insufficient_data`.
  6. `relationships`: top `entity_relationships` by type/weight + `account_proximity` tiers.
  7. `evidence`: top `identity_signals` grouped by type (excluding retracted-by-metadata), plus merge/review status pointers.
  8. `recent`: latest timeline events + media pointers (IDs/titles/timestamps only; no binary payloads).
  9. `provenance`: per-section source tables, row counts, latest `updated_at`/run reference where derivable.
- **UI:** new default **Profile** tab in `frontend/src/pages/EntityDetail.tsx` (existing tabs stay). Sections render empty states honestly. No new charting library; reuse Card/StatRow/HeatmapGrid/GeoMap components.
- **Types:** extend `frontend/src/api.ts` EntityDetail-adjacent types for the profile payload.
- **NL summary:** unchanged; may later consume this dossier, but v1 does not wire LLM output into the profile.

Rejected: materialized snapshot table first (premature — measure read latency; add only if a single-entity aggregation exceeds ~500ms p95), and merging profile data into `entities.metadata` (would corrupt identity truth with derived claims).

## Invariants

- V1: Every profile field is traceable to a named source table + count; inference never presented without confidence/source.
- V2: Retracted links/signals are never presented as active evidence; Facebook Pages are never labeled people.
- V3: Missing layers return explicit empty/insufficient sections with HTTP 200; only a missing entity returns 404.
- V4: Profile reads perform no writes and no collector-DB writes; collector access (if any) is read-only and bounded (`LIMIT`s).
- V5: PDF extraction never records a done-marker for a capped/partial PDF; resume continues from `next_page`.
- V6: Heartbeat keeps advancing during PDF extraction (test-observable), and phase timeout terminates that phase without killing the run.
- V7: No new whole-table loads; all new queries are entity-scoped or `LIMIT`-bounded. Scheduler memory cap unchanged.
- V8: Full suite does not regress below 5,570 passed / 59 skipped baseline (plus new tests).

## Tasks

- T1: PDF instrumentation (stats/progress logs) — `src/pipeline/media_analysis.py`, `tests/test_media_pdf_images.py`.
- T2: Per-PDF caps + resumable partial markers — `src/pipeline/media_analysis.py`, `src/pipeline/media_common.py`, `tests/test_media_pdf_images.py`.
- T3: Off-loop extraction + heartbeat test — `src/pipeline/media_analysis.py`, `tests/test_media_pdf_images.py`.
- T4: Phase timeout default for `media_pdf_images` — `src/pipeline/incremental_runner.py`, `tests/test_incremental_runner*.py` (extend existing nearest test).
- T5: SHA/marker dedup before open — `src/pipeline/media_analysis.py`, `src/pipeline/media_common.py`, `tests/test_media_pdf_images.py`.
- T6: Storage tuning decision from T1 data (code only if justified) — `src/pipeline/media_analysis.py`.
- T7: Fused profile aggregation service + endpoint — `src/api/routes/entities.py` (or new `src/api/routes/entity_profile.py` if file size demands), `tests/test_entity_profile.py`.
- T8: Profile types + Profile tab UI — `frontend/src/api.ts`, `frontend/src/pages/EntityDetail.tsx` (+ small components under `frontend/src/components/` only if needed).
- T9: Verification + docs — `.agents/STATE.md`, `.agents/JOURNAL.md`, this spec status bump.

## Verification

| Check | How |
|---|---|
| PDF caps/resume/dedup/off-loop | `pytest tests/test_media_pdf_images.py` (new) in disposable container |
| Phase timeout wiring | targeted incremental-runner tests + `run_phase_status` row after live run |
| Profile API correctness | `pytest tests/test_entity_profile.py` (new): fake-pool unit tests per section incl. retracted/Page labeling, empty-layer 200, missing-entity 404 |
| UI types/build | `npm run build` in `frontend/` |
| No regression | full suite: `python -m pytest -q tests` in disposable `unifiedanalyzer:latest` (baseline 5,570 passed / 59 skipped) |
| Live media | one incremental/full run: `media_pdf_images` duration + heartbeat continuity + per-PDF logs; confirm no OOM/restart spike |
| Live profile | open a known entity profile; spot-check each section against source tables via read-only SQL |

## Risks

- Partial-PDF resume complexity corrupts done-cursor semantics → marker carries explicit `partial/next_page`; tests cover cap-then-resume.
- Process-pool isolation adds complexity → start with `asyncio.to_thread`; escalate only on measured need.
- Profile aggregation latency on huge entities → entity-scoped `LIMIT`s everywhere; measure p95, snapshot table is the follow-up.
- Sentiment/geography over-claiming → per-section confidence + denominators mandatory; LLM stays optional/subordinate.
- exFAT write tuning without data → T1 measurement gates T6.
