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

## 2026-12-09 quiet sources implemented (uncommitted in working tree)
- Plan + triage: `.agents/handoffs/2026-12-09-analyzer-quiet-sources-plan.md`,
  `.agents/handoffs/2026-12-09-quiet-sources-triage.md`.
- Ledger: `_raw_stages` now executes per-source `RAW_SOURCE_QUERIES` with 10s
  `SET LOCAL statement_timeout`, per-table timeout reporting, no double-count of
  `media_items`/`browser_ingest_events`/`post_tables`. `tests/test_data_quality_ledger_raw_queries.py`.
- Recon: random-UUID cursor replaced by `(first_seen_at,id)` keyset under new
  `recon_bridge_keyset`; old `recon_bridge_since_id` ignored. Manual backfill drained
  backlog to steady state; DB read-back: 9,005 Recon signals, 1,172 created today
  at check time, 0 duplicate `source_record_id`s.
- Facebook Pages: `is_person=false` filtered in `entity_resolver` and
  `facebook_author_resolver`; scorer/face lookup ignore retracted links and
  `metadata.retracted_at` signals. Reversible retraction applied to verified
  Page-only artifacts: 91 entities/links, 1,916 signals; restore dry-run finds same
  91/1,916. Entities not deleted.
- Strava segments: timeline `segment_effort`, segment-start `location_evidence`,
  `shared_segment` signals. Live manual run: 10,514 efforts scanned, 6,845 segment
  location rows, 3 shared-segment signals.
- Telegram locations: timeline metadata enrichment + sender `location_evidence`.
  Manual run: 102 scanned/updated, 41 evidence rows (rest senders unresolved).
- Airbnb: conservative unique normalized name/username host matching, review
  timeline events, listing locations. Manual run: 244 hosts, 8 matched/created
  links, 4,628 review events, 17 listing locations. Reviewers do not create entities.
- Bluesky: profiles load through resolver (DID preferred), bios feed bio-mention,
  DID/handle cache phase implemented. Cache-only manual run created 0 links/signals
  before resolver loaded Bluesky; next scheduler run after restart must verify.
- Instagram: `media_items.kind` already preserves tagged/story/highlight.
  `tagged_in` tagger→tagged is not reconstructible from current data; no collector
  edit made. Collector prompt is handed to Bryan for the collector agent.
- Baseline test failures fixed. Full suite in disposable container:
  `5566 passed, 59 skipped, 5 warnings in 125.71s (0:02:05)` (was 5,538 passed,
  59 skipped, 5 failed).
- Scheduler restart pending: an incremental run was still active at last check;
  restart only when no run is active, then verify next run/RestartCount/ledger.

## 2026-12-13 competitive-upgrade research (Cairn proj_004)
- Proposal: `docs/research/05-competitive-upgrade-proposal-2026-12-13.md`;
  raw harvest: `docs/research/04-unifiedanalyzer-cairn-harvest-2026-12-13.md`
  (E14 copy: `C:\Users\bryan\Projects\theprawnresearch\docs\research\04-...md`).
  Re-grounded locally: 43/43 cited files exist, 69/69 URLs HTTP 200, licenses/
  archival verified via GitHub API. No code edited. Cairn bootstrap wedged
  ~35min; category intents declared directly (i002-i005), concluded ~76min.
- Verified findings needing Bryan decision: InsightFace shipped model weights
  are non-commercial-only (code MIT) — no license gate in repo; face API auth
  (`src/face/api/auth.py`) still unwired (face_mount TODO F4); dead
  `src/face/discovery/*`+`main.py` (2,355 lines, compose-unreachable);
  4 README-linked docs missing; `pyproject.toml` is an empty root-owned
  directory. Top proposal items: phase registry, FAISS snapshot+auth+license
  gate, reversible merge ledger, per-source SLO seam, media manifests.

## 2026-12-13 analyzer reset executed (R1–R5, Bryan-approved)
- Specs for all 17 items: `docs/research/06-specs-17-items-2026-12-13.md` (DRAFT).
- R1 exports: `/home/bryan/reset-exports-20261213/` — identity_labels 2,418 rows,
  calibration pairs 4,158, audit_log 82, decisions JSONL copied. R5 dump:
  `analyzer-reset-20261213.dump` 2,693,591,204 B, pg_restore -l exit 0
  (6,342 entries), sha256 prefix b774da80db59a620. Keep dump until first
  post-wipe full_resolution completes + ledger green.
- R2 stops in order, no run was active. R3: analyzer DB dropped/recreated
  (11 GB → 7.5 MB), derived pdf/video caches already empty, calibration
  joblib deleted (retrainable from R1 labels); model weights kept incl.
  InsightFace `buffalo_l` pack under faces/models (SPEC-09 T0 license gate
  now urgent: buffalo_l = InsightFace open models, non-commercial-only terms).
- R4 verified: schema (49 tables, pgvector) applied, full_resolution running
  from 2026-12-13 16:07Z, 32,803 entities within ~2 min, phases ok in
  sequence, heartbeat fresh. Collector untouched: own postgres container
  restarts=0, started 2026-12-12, DB 72 GB before and after.
- Rollback if needed: stop analyzer stack, pg_restore the R5 dump into
  analyzer DB, start stack. Do not touch collector DB in any rollback.

## 2026-12-14 full-send Step 0 + SPEC-04 executed (Bryan-approved order)
- Triage: `relationship_intelligence` FK failures (2×) root-caused — signals
  targeting deleted/merged entities aborted the phase. Fixed in the shared
  query (EXISTS filter on target entities) + regression test in
  test_pipeline_db_integration2 (31 passed pre/post verified in test compose).
- SPEC-16 T1: gold corpus mined into `src/eval/gold/` — 92 human pairs
  (53+/39−, dashboard decisions) + 2,326 silver auto-positive. Safety-net
  dir `/home/bryan/reset-exports-20261213` DELETED per Bryan (rebuild
  verified complete; labels survive in-repo as gold corpus).
- SPEC-11 T0: docs/analyzer_overview.md restored (condensed), README links
  fixed (0 dead), pyproject.toml directory replaced with real metadata.
- SPEC-10: deleted src/face/discovery/*, src/face/main.py, src/face/pipeline/*
  (compose-unreachable); dead-import tests replaced by
  test_face_worker_entrypoint_contract (79 passed targeted).
- SPEC-04 v1: source_run_status table + src/pipeline/source_runs.py +
  timeline_builder per-source terminal records (ok/empty/budget_truncated/
  failed/skipped). tests/test_source_runs.py green. NOTE: 3 pre-existing
  resolve_entities integration failures in single-DB test compose
  (collection_targets collector table absent) — unrelated, env-only.
- buffalo_l: Bryan accepted 2026-12-14 non-commercial use (SPEC-09 updated).
- Supabase Dec-14: readiness supabase_populated ok, ready_to_export=0.
- Pushed to main 2026-12-14: 82eff38 fix(relationships), e955cf6 feat(eval)
  gold, 1d19e77 docs+pyproject, 850b268 refactor(face) deletion, 253290a
  feat(observability) source-runs, 8208753 docs(agents). Deployed via
  restart while idle 01:01Z; live-verified: relationship refresh OK
  (78/656/491/1212 rows) against the stale-target data that FK-aborted it
  twice on 12-13, source_run_status recorder+SLO OK (test row cleaned),
  health ok. last_sync.txt left uncommitted (pre-existing unrelated mod).
- Batch 2a pushed 2026-12-14: b85cffc refactor(registry) SPEC-11 (70-phase
  registry, characterization tests, runner head sequences generated; 169
  passed targeted, only pre-existing collection_targets env failures),
  32a4d56 feat(metrics) SPEC-12 (SLO+phase-failure gauges, label escaping;
  test caught+fixed released-conn bug). Analyzer restarted: /api/metrics
  live showing SPEC-04 rows already flowing from the 01:02 incremental
  (e.g. facebook/CONTENT_PUBLISHED completion 0.0 — watch it).
  SCHEDULER RESTART PENDING idle window: registry code loads on next
  scheduler restart (running incremental from 01:02Z left undisturbed).
- Batch 2b pushed 2026-12-14: b3130ee feat(ledger) SPEC-01 (merge_decisions
  writer in deterministic convergence + reversal restoring loser rows/links,
  CLI merge-decision-reverse; schema.sql in this commit also carries
  enrichment_jobs), 064ef6e feat(enrichment) SPEC-03/15 (bounded probe queue:
  TTL outcome cache, output/RSS/timeout caps, process-group kill; wired into
  holehe + sherlock phases, leads-only staging unchanged). Tests: SPEC-01 6
  passed (converge→record→reverse verified in test DB), queue+affected 83
  passed. Schema applied live (merge_decisions + enrichment_jobs exist);
  analyzer restarted, health ok; queue live-verified on prod DB (fake hit
  then cached hit, row cleaned). merge_decisions rows=0 until scheduler
  restart loads ledger code (running incremental is pre-registry/ledger).
- Batch 3 pushed + deployed 2026-12-14 (idle-window restart of scheduler +
  face_worker + analyzer; scheduler now running registry+ledger+queue+
  Batch3 code, incremental started 14:00:06Z; schema applied incl.
  media_stage_runs; health ok; media recorder live-verified, row cleaned):
  626ead4 SPEC-08 media stage-batch records (decorator on 8 media phases),
  6c33761 SPEC-09 FAISS snapshot manifests + buffalo_l license gate
  (fail-closed, Bryan non-commercial acceptance) + face auth dependency
  wired in mount (no-op until API_TOKEN set), 56838c4 SPEC-07 graph-NL
  evidence envelope + 30s timeout defaults, 4c982c0 SPEC-05 retrieval
  contract seam (caps K=200/N=10 + recall helper; no behavior change —
  topical still top-3), 1030291 SPEC-02 calibration gate baseline runner
  over human gold v1, 293a338 SPEC-10 lifecycle column (candidate default;
  confirmed-only downstream gating NOT yet wired), dbb3b6d SPEC-13 restore
  preflight (archive manifest + disk/RAM refusal recorded in drill report).
  Targeted tests: 109 media + 16 snapshot/contract + 97 Batch3 (1 lifecycle
  fixture fix) all pass; only pre-existing collection_targets env failures.
  merge_decisions/media_stage_runs rows populate from the 14:00 incremental
  (deterministic_merge/media phases are mid-run secondaries).
- Batch 4 (triage queue) pushed 2026-12-14: ef06ea7 fix(timeline) dedupe
  intra-batch duplicates (facebook/CONTENT_PUBLISHED 4/4 failures root-caused:
  legacy 3-col unique fires where 4-col arbiter cannot), 5bebba6 SPEC-04 RSS +
  SPEC-12 slo_daily rollup, 03dbfa6 SPEC-03 stuck-job reaper, 419582b SPEC-01
  artifact snapshot/reversal, e12bf13 SPEC-09 FAISS publish-on-save +
  buffalo_m approved + license inventory doc (docs/research/07), 0b223b4
  label reimport script, d944d25 docs hygiene (spec statuses, gitignore).
  Ops done: ANALYZER_DB_BACKUP_ENABLED=1 set in .env (scheduled daily 02:00Z,
  retention 7/4/3); fresh manual dump unifiedanalyzer_daily_20261214T143205Z
  (466MB, table-excluded legacy defaults) restore-list verified exit 0 —
  NOTE not a full-data restore point. Human labels reimported: identity_labels
  dashboard_merge 53 + dashboard_dismiss 39 (997 auto_positive pre-existing).
  Full suite: 5656 passed, 26 failed (single-DB env: collector tables absent),
  detector-cache failure fixed by buffalo_m approval. Deployed: schema applied
  (slo_daily/rss/artifact cols), analyzer restarted health ok; SCHEDULER
  RESTART DEFERRED again (incremental since 14:00Z still running at last check;
  it runs Batch3 code incl. ledger — merge_decisions=2 already recorded live).
  API_TOKEN deliberately NOT set: frontend has no auth plumbing (would 401
  Faces page) — enforcement queued behind frontend wiring (inventory doc).
  Alert dedupe triage: already implemented in alert_engine via dedupe_key.
- Batch 5 pushed 2026-12-14: 172841a fix(timeline) exclude already-present
  3-col keys (facebook root cause v2: occurred_at drift vs existing rows —
  live-verified exec build inserted 1,362 facebook events ok), 7541a64 SPEC-05
  caps enforced at topical/lexical call sites, c4184f6 SPEC-10 lifecycle
  predicate + propagation gate (rejected/retired skipped; strict
  FACE_CLUSTER_REQUIRE_CONFIRMED opt-in), 481562d SPEC-02 adjudication queue
  (108 unlabeled) + calibration baseline on 92 human (P=0.86/R=0.92 hard rule),
  4634bae SPEC-17 spike (docs/research/08: provenance 100%, multi-source 0/635
  -> conditional GO with volume-based corroboration), dcefb1e SPEC-14 trust
  packet builder + manual packet backups/db/trust-packet-20261214.json
  (verified, sha256 81a42a85...), 4f8aecb SPEC-09 token: frontend sends Bearer
  on /face* (VITE_FACE_API_TOKEN baked, gitignored env files), API_TOKEN set
  in root .env, dist rebuilt, analyzer recreated — LIVE verified no-token 401 /
  with-token 200 on /api/face/stats. Targeted tests 19 passed. backup_restorable
  flipped OK (readiness). SCHEDULER RESTARTED 15:35Z after superseding the
  14:00 incremental (marked failed; redo delta-only): new incremental running
  under Batch4/5 code — timeline ok, facebook/CONTENT_PUBLISHED ok (107
  inserted, RSS 322.5MB recorded), dedupe/existing-key fix proven in scheduled
  runs. merge_decisions=2 and media_stage_runs=2 populated under Batch3 code.
- Batch 6 pushed 2026-12-14: a9a5607 SPEC-06 location assertions v1 (377
  assertions built live from 17,143 evidence rows/626 entities, multi_source
  0 as spike predicted; phase registered after location_inference), 0b8fc4a
  SPEC-14 trust packet core+CLI+daily scheduler tick (03:00Z; manual packet
  regenerated via CLI sha256 150caebf..., backup=null since dumps deleted per
  Bryan). Backups REMOVED per Bryan (20G->4M, ANALYZER_DB_BACKUP_ENABLED=0;
  backup_restorable will degrade again — accepted no-storage decision).
  Scheduler restarted 16:14Z same day at Bryan's direction (15:35 incremental
  superseded/marked failed, delta-only redo): Batch6 code live — incremental
  from 16:18:04Z running, timeline ok, facebook ok (110 inserted, RSS
  recorded), trust-packet tick fired on startup (sha256 ec17a639...).
  Targeted tests 24 passed.
- Remaining: SPEC-02 dual review of the 108 queue (Bryan); watch
  enrichment_jobs population (notification phases late in run) + facebook
  completion trend. All 17 specs now have shipped v1 or spike verdicts;
  no DRAFT specs remain. Scheduler restart DONE 16:14Z (see above).

- Loop batch pushed+deployed 2026-12-15: 024e96e fix(enrichment) false
  rate-limit classification (tqdm "429" substrings + holehe legend line) ->
  bounded regex + legend-line exclusion, probe RSS caps 128->512MB measured
  (sherlock peaks 476MB; live holehe now hit). d611395 fix(ledger)
  export_gap only for exportable indicators (instagram/threads cleared live;
  remaining gaps whatsapp+recon are collector/entity-resolution dependent).
  8640c99 LLM adjudication of 108 queue (all label 1: 50 high/58 medium
  confidence, source=llm_adjudication_v1 NOT human gold; Bryan spot-checks
  mediums). Analyst path proven live via real API smoke (add_note -> case ->
  item -> export; readiness analyst_value_path_proven ok). Scheduler restarted
  02:15Z (superseded 01:21 incremental, delta redo): full_resolution running
  under all loop code from 02:16:21Z. Backups remain OFF per Bryan (dump-free).
  Phase failures 7d watch: media_pdf_text x1, relationship_intelligence x2
  (both pre-fix windows).
- Remaining: Bryan spot-check of 58 medium-confidence LLM labels; watch
  enrichment_jobs outcomes under fixed classify/caps in scheduled runs;
  collector-side gaps (whatsapp QR, recon orphan rate) are collector-owned.

- Monitor (loop mode, 2026-12-15): src/pipeline/monitor_watch.py runs live
  every 30m via host cron (docker exec scheduler -> seagate monitor.log).
  Baseline: facebook PASS (10/10 ok), enrichment EMPTY (no post-fix jobs
  yet — notification phases late in current full run), phase failures 7d
  WATCH (relationship_intelligence=2 pre-fix, media_pdf_text=1),
  readiness degraded = collector_production_surfaces + data_quality_ledger
  (recon only). WhatsApp QR scanned by Bryan (ledger whatsapp ok).

- Triage T00–T13 shipped+deployed 2026-12-15 (Bryan full-send; plan in
  `.omo/plans/2026-12-15-triage-risks-specced-tasks.md`, gitignored):
  `64eadbb` recon scope platform_id resolution + counters (live baseline
  sampled 1000 obs: 533 scoped, 32 platform_id hits, 54 username hits;
  147/235 scoped pairs in social_users — minting widened in
  entity_loaders, applies next full_resolution); `84725e5` optional-token
  auth all routes (live API_TOKEN set -> 401/200 verified, health exempt),
  required POSTGRES_PASSWORD, SSLMODE env, face_worker root->appuser
  (exFAT evidence, indexing verified), backups stay OFF, env inventory
  test, CI frontend build fix, CORS scoped, SMB legacy deleted;
  `bcfc4a6` god-module splits + util leaf cycle breaks + phase
  to_thread/RSS (PHASE_WORKER_POOL/PHASE_RSS_CAP_MB). Full suite:
  5646 passed/69 skipped/0 failed (container, no-DB); frontend build OK.
  Deploy: scheduler run c4ebc6ce superseded (marked failed, delta redo),
  analyzer+scheduler+face_worker recreated; readiness ok=True 11/13,
  0 critical_failed. Collector untouched. Known flakes: readiness
  outer-timeout test is timing-sensitive under load.

## Next
1. Restart scheduler + analyzer only when no `analysis_runs` row is running;
   confirm RestartCount, next incremental/full completes, ledger Airbnb/Bluesky/Recon
   raw counts >0, Bluesky links/signals after resolver load.
2. Confirm face collisions stay 0 (drive xref logs post_link_purge), lexical_nlp
   ends early, and no new OOM in media_pdf_text/media_video_frames.
3. Instagram `tagged_in`: collector agent implements explicit tagger→tagged payload
   + backfill re-scrape; analyzer consumes only after contract exists.
4. Readiness: WhatsApp QR scanned by Bryan 2026-12-15 — ledger whatsapp ok,
   yield floor ok; collector_production_surfaces still degraded on
   non-WhatsApp sub-evidence. Ledger 18/19 ok (only recon gap). Supabase
   populated OK since Dec-14 reset.
5. ~14 Dec: re-test Supabase PostgREST. Do nothing on Supabase before then.
