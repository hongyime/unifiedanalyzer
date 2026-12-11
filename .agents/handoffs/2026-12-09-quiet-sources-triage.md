# 2026-12-09 quiet sources + new collector tables triage

Read-only checks against current `unifiedanalyzer` `HEAD`, read-only collector/analyzer queries, and current source. No Supabase. No writes.

## Quiet sources

- **Airbnb:** collecting. `airbnb_listings`, `airbnb_hosts`, `airbnb_reviews`. Current sample: 361 total listings; 348 in 24h; ~4,594 reviews; 243 hosts. In one 24h ledger check: 348 listings + 3,234 reviews + 239 hosts. Analyzer simply did not run `RAW_SOURCE_QUERIES`.
- **Bluesky:** collecting profiles only. `bluesky_profiles`, `bluesky_handle_resolution_cache`, `bluesky_stream_receipts`. No `bluesky_posts`. Firehose canary reads only profile-change DIDs, not posts. `probed_at`, `indexed_at`. Analyzer `RAW_SOURCE_QUERIES.bluesky` wasn’t executed.
- **Recon:** collecting. `recon_observations` ~171k, `recon_targets` ~46k. 5.6k first-seen in 24h; 31.7k in 7d. Bridge `_fetch_recon_rows` uses `ro.id > cursor ORDER BY ro.id`, random UUID; saved `recon_bridge_since_id=fffff035-…` leaves 0 rows after it. Last `identity_signals source_table='recon_observations'` Nov 30. Candidate backlog since Nov 30: **27,539**. No duplicate `source_record_id`. `_already_bridged(source_table,source_record_id)` index absent. `entity_platform_links` active `(source, lower(platform_username))`, not `lower(platform_username)`; query has no `source`. Recon `first_seen_at` has no index. Bounded scan allowed; no collector schema change.
- **Ledger `recon_observations`:** `last_seen_at`, which has no index; `first_seen_at` alternative available. `recon_targets` uses `created_at`. `telegram_messages` relevant query uses `collected_at`, not `platform_created_at` for ledger.

## Facebook `is_person`

`facebook_profiles.is_person`: 319 total; 257 `is_person=false` Pages; 62 true people; 0 null. Both `entity_resolver` and `facebook_author_resolver` create entities/links. Main query uses `platform_user_id`; Facebook-author query joins `facebook_profiles.username=facebook_posts.author_username`, chooses `fp.platform_user_id`, falls back to `author_username`. `COALESCE(is_person,true)`. No non-person entity marker currently used. `entities.metadata`, `entity_platform_links`, `retracted_at`. **74 Page-only active entities; 74 Pages linked; 183 Pages unlinked; 962 identity_signals on Page-only.** Existing signal types in that count: `cross_platform_link` 891, `username_exact` 54, `username_similar` 17. No `identity_signals.retracted_at`; proposed `metadata.retracted_at` + `metadata.retraction_reason`, scorer exclusion. No delete.

## Strava

`strava_segment_efforts` ~8.4k; `strava_segments` ~3k; `platform_effort_id`, `platform_activity_id`, `platform_segment_id`, `platform_athlete_id`, `segment_name`, `elapsed_time_s`, `distance_m`, `avg_grade`, `start_index`, `end_index`, `collected_at`. `strava_segments` start/end lat-lng. `strava_activities.start_date`, `strava_athletes`. `shared_route_origin` uses route origin, not per-segment sharing. `kind='segment_effort'`; `shared_segment`. Unrelated uncommitted collector Strava edits in `unifiedcollector`; coordinate.

## Telegram

`telegram_message_locations` currently ~102. `id`, `platform_message_id`, `chat_id`, `latitude`, `longitude`, `is_live`, `venue_title`, `venue_address`, `collected_at`. Contract + raw ledger already contain table. No timeline/location output yet. Match message + chat. `location_evidence`. Live weighting.

## Instagram tagged/story

`media_items.kind`: Instagram `post`, `tagged`, `story`, `highlight`, `profile`; counts sampled 96,474 / 44,720 / 37,970 / 4,163 / 482. `storyItemMedia`, `getTagged`, `getStories`, `_download_and_save`, `_insert_media_row`. `store_cid` namespaced. `kind` preserved. `collection_surface` unknown separate. `metadata->>'kind'` check insufficient. `instagram_posts` tagged matching 133 not reliable. No `tagged_in`. `_record_users(context="tagged")` receives no `owner`, tagger, tagged-account, or explicit pair; `social_users` flat `contexts` cannot recover pairing. `_archive_browser_capture` not called for type `users`. Raw tagged GraphQL responses are reduced to `{media,users}` before ingest and are not emitted as relationship records. `tagged_in` needs explicit collector payload or new inference evidence. Tagged/story media itself doesn’t need collector kind fix.

## Baseline test failures on unmodified `HEAD`

1,968 transcript events; session plan recovered. Baseline test run in disposable `unifiedanalyzer:latest`, repo read-only, empty env: **5 failed, 5,538 passed, 59 skipped, 5 warnings in 130.77s**. Failed:
- `tests/test_face_bridge_audit.py::test_face_worker_dedupes_collector_media_by_stable_media_id`
- `tests/test_pure_functions_batch109.py::TestTypeWeightConstants::test_all_weights_between_0_and_1`
- `tests/test_pure_functions_batch32.py::TestIdentityScorerRemainingConstants::test_type_weight_all_values_in_range`
- `tests/test_scorer_and_registry.py::test_type_weight_matches_feature_order`
- `tests/test_scorer_and_registry.py::test_scoring_signals_matches_type_weight`
