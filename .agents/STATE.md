# STATE — unifiedanalyzer (2026-12-06)

Full pre-2026-12-06 state (Supabase recovery, Phase 0/1 plan, Oct–Nov history)
archived verbatim in `.agents/handoffs/2026-12-06-state-archive.md`.
Bryan-approved 10-phase plan: `.agents/handoffs/2026-10-14-unifiedanalyzer-final-plan.md`.

## Standing decisions (Bryan)
- Supabase: $0-preserving, 1-week retention, 15-min host cron exporter. PostgREST
  returns 402 `exceed_db_size_quota` (org level) until the ~14 Dec reset — do
  nothing on Supabase before then. Direct-DB export path works.
- Storage: real disk path `/media/seagatefatgreenNADD046Gunified/...`, never `/media/sg-ultra`.
- All new collector tables are in Analyzer scope.
- Phase 1 green-lit 2026-12-06 ("full send"), Supabase excluded.

## Done 2026-12-06 (all pushed to main, scheduler src is bind-mounted)
- `6c1766a` topical_similarity: centroids via pgvector `avg()` + top-3 pairs per
  entity (`TOPICAL_MAX_PAIRS_PER_ENTITY`). It OOM-killed every full_resolution
  since 12-03. First completed full_resolution since 2026-09-29: 12-06 00:49 UTC.
- `5909c7d` dropped collector `tiktok_dm*` / `dm_hook_heartbeat` removed from
  contract + account_proximity (contract now 56 tables, live validation ok).
- `dcaf3da` timeline: the 600s phase cap cancelled the build inside
  telegram/REPLIED every run, so whatsapp/tiktok/youtube/lemon8/threads/
  facebook/website/x had no new events since late Sept. Telegram queries now
  `DESC NULLS LAST` (index scan, 6s/page instead of a seq scan), per-source
  budget `TIMELINE_SOURCE_BUDGET_SECONDS` (300), `PHASE_TIMEOUT_<NAME>`
  overrides (timeline 3600). Verified: the 02:12 incremental built every source
  in ~6 min.
- `d5e15af` faces: drive kNN xref re-applies the unsafe-link purge (3 cluster
  collisions -> 0, readiness face_identity_safety ok).
- `b126e52` lexical_nlp: stop when a batch only repeats already-tried
  candidates (2 orphan embeddings looped until the phase timeout).
- `cc4a1b7` media: any-source analysis batches are shared round-robin by source
  (website/search images used to fill every phash/exif/face batch; IG/FB/X/
  TikTok/Pinterest/Snapchat media got none). `MEDIA_FAIR_WINDOW_DAYS` (7).
- Phase 1 (split service names) verified: no legacy names; service list comes
  from the collector source-matrix; ledger reports the split sources.

## Verified live 2026-12-06 04:15 UTC
- incremental f9d25981 completed 04:08 (first since 09-23); scheduler restarted
  04:09 with every fix above loaded.
- One-off phash/exif pass: rows for all 15 media sources incl. facebook,
  instagram, pinterest, snapchat, tiktok, x.
- Ledger: 14 ok (was 6). Not ok: whatsapp (QR unpaired), strava export_gap
  (Supabase, after ~14 Dec); airbnb/bluesky/recon quiet.
- Readiness: face_identity_safety re-cleared (2 collisions left by the
  pre-restart run's old drive xref). Still failing, all external: supabase,
  collector surfaces (whatsapp), browser hourly yield floor (collector side).

## 2026-12-09 (Claude)
- 12-06..08: 3 full + 7 incremental completed, but 9 runs died to OOM kills
  (scheduler cap 1.5 GB), mostly in content_fingerprint and contact_extraction,
  which loaded every telegram message (2.3M) into Python.
- `8944065` content_fingerprint: linked account ids only (SQL ANY), newest 500
  texts per account, 2000 chars. Dry run 217 MB, 2,787 entities.
- `07adebd` contact_extraction: linked ids only, server-side cursor, scan while
  streaming. Dry run 64 MB, identical signals.
- Scheduler restarted 23:24 UTC with both; incremental f6573ea6 was stopped
  for the deploy (marked failed). Next: confirm the next runs complete with 0
  restarts; other pre-death steps seen once each: media_pdf_text,
  media_video_frames.

## Next
1. Next full_resolution (~12:49 UTC): confirm completed, face collisions stay 0
   (drive xref now logs post_link_purge), lexical_nlp ends early.
2. Collector tables added 12-04/05 not yet read by the analyzer:
   `strava_segment_efforts`, IG tagged/story media, FB walk `is_person`,
   telegram locations, snapchat vault media.
3. Readiness criticals left: collector_production_surfaces (WhatsApp unpaired
   — Bryan re-scans QR); supabase_populated (wait for ~14 Dec quota reset).
4. Pre-existing test drift (not from this work): test_scorer_and_registry
   registry drift (2), test_pure_functions_batch65 (4, host-only),
   test_face_bridge_audit face_worker dedupe (1). Host python lacks
   rapidfuzz; run suites in a throwaway `unifiedanalyzer:latest` container
   with pytest installed to /tmp.
5. ~14 Dec: re-test Supabase PostgREST. Do nothing on Supabase before then.
