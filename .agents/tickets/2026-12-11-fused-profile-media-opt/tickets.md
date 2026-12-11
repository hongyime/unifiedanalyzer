# Tickets: Media PDF optimization + fused entity profile (Option C)

Source: `.agents/specs/2026-12-11-fused-profile-media-opt.md` (DRAFT) | Created: 2026-12-11
Ordering: Media track (T1→T6) and Profile track (T7→T8) are independent; T9 closes both. Within media, T1 gates T6. Within profile, T7 gates T8. No cycles.

## T1: PDF extraction instrumentation
- Depends on: none
- Files: `src/pipeline/media_analysis.py`, `tests/test_media_pdf_images.py` (new)
- Do: per-PDF stats/logs (pages, images seen/written, bytes, seconds, write seconds, cap hits); phase stats gain `slowest_pdf_seconds`, `timed_out_pdfs`. No behavior change.
- Acceptance: new tests assert stats shape; live/manual run shows per-PDF log lines in scheduler log.
- Done when: acceptance passes AND no existing test breaks.

## T2: Per-PDF caps + resumable partial markers
- Depends on: T1
- Files: `src/pipeline/media_analysis.py`, `src/pipeline/media_common.py`, `tests/test_media_pdf_images.py`
- Do: env caps `MEDIA_PDF_MAX_PAGES_PER_RUN` / `MEDIA_PDF_MAX_IMAGES_PER_PDF`; capped PDFs write partial marker (`partial: true, next_page`) and are resumed next run; done-marker only on completion.
- Acceptance: cap-then-resume test processes all pages across two calls; duplicate-marker test shows no double-count.
- Done when: acceptance passes AND no existing test breaks.

## T3: Off-loop PDF extraction (heartbeat-safe)
- Depends on: T2
- Files: `src/pipeline/media_analysis.py`, `tests/test_media_pdf_images.py`
- Do: move `fitz.open`/page iteration/`extract_image` off the event loop (`asyncio.to_thread` first; process pool only if measurements demand).
- Acceptance: heartbeat-advance test during slow fake extraction; existing media tests pass.
- Done when: acceptance passes AND no existing test breaks.

## T4: Dedicated `media_pdf_images` phase timeout
- Depends on: T3
- Files: `src/pipeline/incremental_runner.py`, nearest existing runner test (extend; do not duplicate)
- Do: add default timeout for `media_pdf_images` in `_PHASE_TIMEOUT_DEFAULTS` (env override already supported).
- Acceptance: unit test asserts default resolves >0 and env override wins; live run records phase status within budget.
- Done when: acceptance passes AND no existing test breaks.

## T5: Dedup-before-open (SHA/marker)
- Depends on: T2
- Files: `src/pipeline/media_analysis.py`, `src/pipeline/media_common.py`, `tests/test_media_pdf_images.py`
- Do: skip opening PDFs whose SHA already has a complete marker + matching image-row count.
- Acceptance: fake already-processed PDF performs zero opens/writes; incomplete marker still processes.
- Done when: acceptance passes AND no existing test breaks.

## T6: Storage tuning (data-gated)
- Depends on: T1 (measurements), T3
- Files: `src/pipeline/media_analysis.py` (+ env/compose docs only if a staging dir is introduced)
- Do: only if T1 shows writes >70% wall time: bundle writes per PDF, evaluate local staging + async copy, or adjust worker count — each with before/after numbers. Otherwise close as “no change, evidence recorded”.
- Acceptance: recorded before/after phase duration on same batch; no regression in image counts.
- Done when: acceptance passes (or evidence-based no-change) AND no existing test breaks.

## T7: Fused profile API
- Depends on: none (independent of media track)
- Files: `src/api/routes/entities.py` (or new `src/api/routes/entity_profile.py`), `tests/test_entity_profile.py` (new)
- Do: `GET /api/entities/{id}/profile` aggregating identity/faces/geography/behavior/sentiment-language/relationships/evidence/recent with per-section provenance, confidence, counts; retracted links/signals excluded from active evidence; Pages labeled non-person; empty layers → explicit empty sections (200); missing entity → 404.
- Acceptance: unit tests per section incl. retracted/Page labeling and empty-layer cases; manual spot-check vs SQL.
- Done when: acceptance passes AND no existing test breaks.

## T8: Profile tab UI
- Depends on: T7
- Files: `frontend/src/api.ts`, `frontend/src/pages/EntityDetail.tsx` (+ `frontend/src/components/` only if a reusable section component emerges)
- Do: default “Profile” tab rendering T7 payload with provenance footer; keep all existing tabs/behavior.
- Acceptance: `npm run build` passes; manual open of one rich + one sparse entity shows honest empty states.
- Done when: acceptance passes AND no existing test breaks.

## T9: Verification + docs closure
- Depends on: T6, T8
- Files: `.agents/STATE.md`, `.agents/JOURNAL.md`, `.agents/specs/2026-12-11-fused-profile-media-opt.md` (status bump)
- Do: full suite in disposable container vs 5,570/59 baseline; one live run read-back (phase durations, heartbeat, ledger); update spec status.
- Acceptance: full-suite summary line recorded verbatim; live `run_phase_status` for `media_pdf_images` shows bounded duration.
- Done when: acceptance passes AND no existing test breaks.
