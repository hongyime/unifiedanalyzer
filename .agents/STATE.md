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

## Done 2026-12-06
- Full resolution had not completed since 2026-09-29. Since 12-03 every run was
  OOM-killed (kernel memcg kill, scheduler cap 1.5 GB) right after
  `content_embedding`, in `topical_similarity`: it pulled ~190k raw embeddings as
  text + Python float lists. Centroids now via pgvector `avg()` in SQL (verified
  identical to 2e-7 on the 40 largest entities); output capped to each entity's
  top-3 neighbours (`TOPICAL_MAX_PAIRS_PER_ENTITY`, 0 = off) — the 0.95 threshold
  alone gave 1.4M pairs. Dry run on live data: 13,078 signals, 304 MB peak, 70 s.
- Collector dropped `tiktok_dm`, `tiktok_dm_thread`, `dm_hook_heartbeat` (collector
  a15dfc3c). Removed from `account_proximity.py` (was raising UndefinedTable),
  the contract and `docs/collector-contract.md` (now 56 tables). Live contract
  validation: ok, 0 missing tables/columns.
- Scheduler restarted 22:36 UTC with the fix.

## Next
1. Confirm a `full_resolution` row reaches `completed` (run takes ~2-3 h).
2. Phase 1: wire collector tables added 12-04/05 (`strava_segment_efforts`, IG
   tagged/story media, FB walk `is_person`, telegram locations, tiktok comments,
   snapchat vault media) into contract + ledger; derived-evidence paths for
   facebook, threads, tiktok, pinterest, snapchat, exposure (ledger: raw but no
   analyzer evidence).
3. Readiness criticals still failing: face identity collisions; collector surfaces.
4. Pre-existing test drift (not from this work): `test_scorer_and_registry.py`
   14 fail (registry drift), `test_pure_functions_batch65.py` 4 fail.
5. ~14 Dec: re-test Supabase PostgREST.
