# Analyzer quiet sources and new collector data — corrected hand-off

Date: 2026-12-09. Scope: `unifiedanalyzer`. No Supabase. Analyzer reads collector read-only. No collector schema/index changes. No deletion; Facebook Page retraction, if applied, is reversible. Scheduler cap 1.5 GB; new readers are SQL-filtered and bounded.

## Source of truth and corrections to original plan

Canonical recovery artifact. Original generated plan remains in Claude plan storage; findings on `HEAD` supersede contradictions.

- **Bug A:** production `_raw_stages` never ran `RAW_SOURCE_QUERIES`. Fixed per source with 10 s `SET LOCAL statement_timeout`, per-table timeout reporting, no failure of unrelated queries, and no double-counting `media_items`, `browser_ingest_events`, `post_tables`, or source rows. Existing shared `media_items`, `browser_ingest_events`, and all verified `post_tables` overlaps are covered by per-source queries.
- **Bug B:** recon random-UUID `id` keyset cannot page. Replace with `(first_seen_at, id)` keyset, new pipeline-state key, backlog initial `2026-11-30`, bounded ticks, set-based `_already_bridged`, old `recon_bridge_since_id` ignored.
- **Facebook:** `facebook_profiles.is_person=false` means Page. Filter `entity_resolver` and `facebook_author_resolver`; suppress human-only signals; preserve `COALESCE(is_person, true)`. Currently 257 Pages / 62 people; verified 74 Page-only active entities + 962 signals. Reversible cleanup targets only verified Page-only analyzer artifacts, never deletes. Separate approval restriction already granted by Bryan for retraction, not deletion.
- **Telegram:** `telegram_message_locations`, contract, raw ledger query already exist. Phase 4b adds timeline/location output; no duplicate raw registration.
- **Strava:** `strava_segment_efforts`, `strava_segments`; kind `segment_effort`; `shared_segment`; coordinate with unrelated collector Strava work. Segment start locations. Bounded keyset. Never overwrite collector edits.
- **Airbnb:** `airbnb_listings`, `airbnb_hosts`, `airbnb_reviews`; hosts→links; reviews→timeline/text; listing location; reviewer no entity inflation.
- **Bluesky:** profile-only collector. `bluesky_profiles`; `username_exact`, `username_similar`, `bio_mention`; DID→handle `bluesky_handle_resolution_cache`; no timeline until posts/feed exist. No collector change.
- **Instagram:** `media_items.kind` already preserves `tagged`, `story`, `highlight`, `profile`, `post`. Earlier check of `metadata->>'kind'` was wrong. Live tagged/story counts are not absence. `collection_surface=unknown` is separate. `kind="tagged"` does **not** contain tagger→tagged-account. `tagged_in` requires explicit collector relationship payload or proof current sources suffice; current reconstruction test found no support. No collector edit.
- **Baseline:** before changes 5,538 passed / 59 skipped / 5 failed. Failures: `test_face_worker_dedupes_collector_media_by_stable_media_id`; `test_all_weights_between_0_and_1`; `test_type_weight_all_values_in_range`; `test_type_weight_matches_feature_order`; `test_scoring_signals_matches_type_weight`. Fix at root; no test deletion/skipping. Registry updates preserve existing feature order; `likely_synthetic_avatar_pair=-0.35` may be intentional negative evidence pending verification. Face test is stale source-grep pending behavioral check.

## Execution checklist

- [x] Step 0 corrected hand-off + triage.
- [x] Phase 1 ledger raw queries + de-duplication + timeouts; tests `tests/test_data_quality_ledger_raw_queries.py`; read-only live check positive raw counts. Full suite pending final.
- [x] Phase 2 Recon keyset + backfill; tests `tests/test_recon_bridge_keyset.py`, `tests/test_recon_bridge_cursor.py`; manual backfill drained.
- [x] Phase 3 Facebook Pages; tests `tests/test_facebook_pages_not_people.py`; reversible retraction applied (91/1,916), restore dry-run verified; no collector schema changes.
- [x] Phase 4a Strava; tests `tests/test_strava_segment_timeline.py`, `tests/test_shared_segment_signal.py`; manual run 10,514 efforts, 6,845 locations, 3 signals.
- [x] Phase 4b Telegram locations; tests `tests/test_telegram_location_evidence.py`; manual run 102 scanned/updated, 41 evidence.
- [x] Phase 4c Airbnb; tests `tests/test_airbnb_ingest.py`; manual run 8 matched hosts/links, 4,628 reviews, 17 locations.
- [x] Phase 4d Bluesky; tests `tests/test_bluesky_identity.py`; resolver/bio/cache implemented. Cache-only manual run 0 links/signals before resolver load; verify after scheduler restart.
- [x] Phase 4f Instagram tagged/story; existing media pipeline verified (`media_items.kind`); `tagged_in` not supported by current data — collector prompt required, no collector edit made.
- [ ] Phase 4e Recon breadth — optional decision, not blocking.
- [x] Fix 5 baseline failures.
- [x] Full tests in disposable `unifiedanalyzer:latest`: `5566 passed, 59 skipped, 5 warnings in 125.71s (0:02:05)`.
- [ ] Scheduler/analyzer restart + next-run acceptance (pending no active run); verify RestartCount and ledger.

## Required invariants per phase

New tests must fail before and pass after. Full suite no regression. No whole-table load. No Supabase. No collector DB writes. No schema/index change. No stale run lock; mark stale `analysis_runs` failed if restarting. Restart scheduler + analyzer only if active phase requires it and no run is active; stop + mark failed if stopping active run. Record commit SHA only if committed; test command + verbatim summary; live read-back; peak MB + seconds; verify no duplicates; verify `RestartCount`; verify no Supabase. Keep `last_sync.txt`, unrelated edits, other agents’ work.

## Escalate

Any collector schema/index change; any collector edit; any Supabase; any deletion (retraction only as explicitly approved); any existing Facebook Page removal beyond verified Page-only `retracted_at` + metadata retraction; any contradiction in actual `HEAD`.
