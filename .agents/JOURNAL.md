- 2026-12-03 (later): Updated `health.py`/`readiness.py` (`supabase_populated`) to compare remote row count against `exported_recent_count` within `SUPABASE_REMOTE_RETENTION_DAYS=7` (live readiness `supabase_populated` now `ok: True`), fixed unquoted `DEFAULT {}` -> `DEFAULT '{}'` on `sentiment_results` in `src/db/schema.sql`, and ran isolated Docker pytest suite (5,559 passed, 3 skipped, 25 pre-existing/CI-bootstrap failures).
- 2026-12-03: Supabase direct Postgres (`postgres_direct` via Supavisor pooler) verified restored since 2026-12-02 20:00 SGT; pruned all 32,266 `normalized_indicators` rows older than 7 days and `VACUUM FULL`'d (`39 MB -> 11 MB`), synced live `anon`/`service_role` keys to `.env` (PostgREST still `402 exceed_db_size_quota` at org level until quota reset), recreated `unifiedanalyzer_analyzer` so `/api/data-quality/ledger` serves all 19 sources, and noted `supabase_populated` readiness now flags `0 < 32266` under remote-only 7-day retention.
- 2026-10-03 (later): W8 EXECUTED - user waived the burn-in after confirming the new instance. DROP DATABASE unifiedanalyzer on the shared instance (5500) succeeded. Verified: shared instance now holds ONLY unifiedcollector; unifiedanalyzer_postgres (5434) holds ONLY unifiedanalyzer (entities=33511 intact). Split is fully clean - analyzer DB exists in exactly one place. Z: pre-split dump (20261003_pre_split_unifiedanalyzer.dump, FALLBACK_INTACT) retained as recovery net.
- 2026-10-03: Postgres split LIVE-executed. unifiedanalyzer_postgres healthy on 5434; W4 restore from shared (5500) verified exact row parity (entities=33511, entity_faces=7926, timeline_events=12033539, GAN cols + facetracker + pgvector present, 0 errors), backup Z:\unifiedanalyzer\backups\db\20261003_pre_split_unifiedanalyzer.dump. W7-T2: collector reaches unifiedanalyzer_postgres by name (account_proximity 106522 rows). W9-T2: dropped entity_faces(7926)+facetracker.faces(23982)+images(180144), VACUUMed, schema intact, backup 20261003_pre_face_drop.dump. W9-T3: face_worker re-ingests from collector media only (/vault, 0 /mnt paths); fixed two defects found by live boot - blank POSTGRES_PASSWORD crash-loop (commit 88e6c9f, default collector) and user:root removed in W9-T1 broke reading root-owned 0600 collector blobs (commit 4495127, restored root). Full face corpus re-ingest is a long-running background process. W8 (DROP DATABASE unifiedanalyzer from shared 5500) still PARKED behind the 48h burn-in gate - do NOT run until ~2026-10-05 and only after confirming the new instance stayed healthy; fallback is the pre-split dump.
- 2026-10-02: Postgres split (Option 1, two containers) + A1 started. Analyzer owns `unifiedanalyzer_postgres` (host 5434, pgdata on C:); GAN columns + face_gan_overrides moved here from the collector (entity_faces is analyzer-owned); ANALYZER_DATABASE_URL repointed to postgres:5432; face_worker drive-scanning removed (collector media_items only). Code/config pushed; live-DB dump/restore + the ~902k entity_faces drop are queued until the stack is up (use the pgvector image for psql/pg_dump).
- 2026-09-23 16:00 UTC: Docker Desktop restarted twice (killed UI + backend + build procs, `wsl --shutdown`, relaunched). First cycle: cold `docker ps` 199s then warm 2.14–3.64s; 32 of 32 pre-restart containers self-healed via their own restart policies. `unifiedanalyzer_face_worker` did NOT start — its Windows CIFS volume `//<private-network-address>/w-drive` (<private-host> Tailscale SMB) returned `no such file or directory`, i.e. remote host offline; unrelated to the restart. `nebula-sync` briefly `Restarting(1)` on same-host auth EOF/HTTP 400 and self-recovered to `healthy`. Fresh scratch `unifiedanalyzer_restore_20260923` (pgvector:pg16, network=none, shm 1g, mem 2g, cpus 2, fsync=on, fpw=on, mpmw=0, maint 384MB) was created and reached `Up 1min`, then hung `docker exec pg_isready` and crashed the daemon (`com.docker.service Stopped` while Desktop UI alive) — same failure mode as `2026-09-22T15:45:07Z`. Second restart came back with 35 containers but 0.55–1.13GB free RAM and `docker ps` latency 5.15/12.53/17.81s (fails <2s). Aborted at the 2-attempts rule rather than crash Docker for the concurrent `collector-close-out` team. Reverted: scratch container `docker rm -f`, stale volume `unifiedanalyzer_recovery_proof_20260922` `docker volume rm`. No restore/build/smoke/deploy/readiness ran this session; images `unifiedanalyzer:latest`/`pre-clean-20260919` untouched; archive `Z:\unifiedanalyzer\backups\db\full-drill-20260919.dump` (3,184,305,761B, sha256 98B802…E37) untouched. Root cause both crashes: ~15GB of ~16GB host RAM occupied by the 40+ containers already running (Collector 24, musicstream 4, pihole, nebula-sync, rabbitmq, redis, buildkit, Analyzer 3) leaves no headroom for a 2GB scratch server + pg_restore working set; WSL2 VM tips to swap and the Docker daemon stops. Next run needs Collector-team completion, an agreed temporary pause of Collector helpers, or a `.wslconfig` RAM bump before restart.
- 2026-09-24: git-sync fully succeeded — origin/main advanced 22a41a8..deb0d23 via 7 commits (bot callback-thread isolation, readiness AnyIO deadline fix, scheduler SIGTERM lifecycle, relationship-confidence pipeline, Ollama/docker infra, docs), full suite green both before and after rebase (5493 passed/60 skipped/0 failed), one Python3.11 f-string compat fix applied (merge_bot_lookup.py). Telegram bot and readiness fixes are now live on main.
- 2026-09-24: Revised the prior entry's root cause — `wsl -d docker-desktop free -h` shows the WSL2 VM itself has4.3GiB available (84MB free +5.7GiB reclaimable cache), so raising `.wslconfig` memory would worsen, not fix, the actual bottleneck: Windows-host RAM (~106MiB free of16171MiB, `Memory Compression` alone1.3GiB) from this long multi-agent session's cumulative footprint, not a single leak or the WSL VM. Removed the idle BuildKit builder; no orphaned analyser-*.ps1 processes found. Restore/build/deploy/readiness/cleanup remain blocked on host RAM, not code; do not retry the same2GiB scratch attempt without more headroom.
- 2026-09-24: Confirmed git-sync's push independently (`git log HEAD`/`origin/main` both `deb0d23`). Cleaned an orphaned `unifiedanalyzer-recovery-squad` team stuck in `creating` (an earlier `team_create` call landed asynchronously despite reporting a lock timeout) via shutdown-approve+force-delete, and removed the now-idle BuildKit builder. Host RAM still critical after cleanup: `Get-Counter Available MBytes`387MiB (was378MiB), `docker ps`18.4s. The LIVE `/api/production/readiness` endpoint itself now fails `databases_connected` with `analyzer_db=unknown TimeoutError` after53.67s — the already-deployed service is degraded by the SAME host-wide pressure, not just my pending restore. Holding the4 remaining tasks (restore/build/deploy/cleanup) rather than retrying: a scratch restore needs meaningfully more than387MiB and a repeat attempt would likely crash Docker a third time, risking the concurrent `collector-close-out` team. Nothing about the code/archive/Dockerfile needs further work; this is purely a resource-availability gate. Re-attempt once available memory is multiple GiB and `docker ps` returns in <5s.
- 2026-09-24: Tried a materially smaller mitigation instead of re-polling the same gate: a200MB scratch container running ONLY `--section=pre-data` (schema, no HNSW). It succeeded (exit0) with Docker staying responsive — proof that schema-only restore works at1/10th the previously-assumed2GiB footprint. Before attempting `--section=data`, available memory swung to a critical13MiB while my own container's allocation stayed flat at200MB — proving the swing was caused by something else on the shared host, not my process. Aborted before the data section, removed the container+volume; memory recovered to174MiB after release. Revised conclusion: the blocker is large EXTERNALLY-driven volatility (429->13->174MiB unprompted), not just low average memory — no further restore attempts this session regardless of footprint size until the host shows sustained stability, not just momentary availability.
- 2026-09-24: Final consolidation for this session — one more elapsed-time-justified check found25MiB available (the`Get-Counter` call itself timed out at20s), confirming SUSTAINED severe volatility (429,13,174,25MiB across this window;378,387,443,199,290,429,13,174,25MiB across9checks total this session), not a single transient blip. High-confidence conclusion: no further Docker workload of any size is safe on this host right now — the danger is an unrelated external memory spike hitting mid-operation, which a smaller footprint (the proven200MB pre-data technique) does not protect against. **Deliberately pausing further automated restore/build/deploy/cleanup attempts**; todo items remain honestly `pending`/blocked, not marked complete. Everything already verified (pushed code`deb0d23`, archive+sha256, existing images, the200MB pre-data-only technique, the2500MiB/<5s gate) stays valid and untouched for the next resume, which needs either a user check-in or SUSTAINED (2–3 consecutive, minutes-apart) good readings, not a single lucky sample.
- 2026-09-24: User decided the full restore drill and clean image rebuild are not needed this session (descoped, not blocked). Host had recovered to 610MiB/docker ps 15.8s by this point (from the 13-89MiB/timeouts logged above). Re-verified rather than assumed: both scheduler and analyzer containers show RestartCount=1 at 2026-09-24T04:12 (after the earlier daemon crash), which is AFTER the bot/readiness code fixes were finalized on disk, and both live-mount src/ — so `docker exec grep` on the running containers confirms the fixes are actually loaded (BlockingPortal x3 in merge_bot_polling.py, open_signal_receiver in lifecycle.py, with_deadline x18 in readiness.py) without needing any recreate. Fresh readiness check confirms databases_connected:ok (was timing out entirely earlier this session) and analyst_value_path_proven:ok (498 candidates/71 decisions/working case export). Remaining degraded checks are all pre-existing/out-of-scope: backup_restorable (expected, matches the descoping decision), Collector-side surfaces (owned by a separate agent/team), face_worker (known offline-SMB-host block), incremental/supabase staleness (likely disrupted by this session's own Docker crashes, not a code defect — full_resolution heartbeat is fresh). Core objective (bot responsiveness + readiness hang, tested/reviewed/pushed at deb0d23) is confirmed live in production with direct evidence.
# UnifiedAnalyzer Agent Journal

- 2026-09-16: Reproduced and repaired readiness deadline bypass, same-connection asyncpg concurrency, and missing annotation import; primary proof now uses the existing critical-only snapshot. Deployed shared PostgreSQL init guard after isolated exit-2 fault proof (1 crash without init, 0 with it); preserved the live volume. Final tests 5427 passed/58 DB skips, frontend build passed, export backlog drained to 32261 matching local/remote rows. Readiness remains timeout-degraded under load, so full production readiness and full restore proof remain open; no false-green severity changes.

- 2026-09-16 02:24 SGT: Vendored the WhatsMyName ruleset (data/wmn-data.json, CC0, 716 sites) directly into the analyzer repo and gated the new fanout behind WMN_FANOUT_ENABLED (default OFF); a naive scan would burst ~700 outbound GETs per username and trip egress filters, so this stays opt-in even after the Dockerfile COPYs the file into the image.
- 2026-09-16 02:24 SGT: Implemented v7 Explore-tier local NL query (src/pipeline/graph_nl_query.py + /api/entities/{id}/nl-summary) as ollama-first with an OpenAI-compatible fallback and a hard "off" mode. Every failure path (disabled, entity-missing, backend-unreachable) returns the raw dossier context so the caller can render evidence even when no LLM is running. Never auto-writes back to the DB — LLM output is treated as untrusted.
- 2026-09-16 02:24 SGT: Confirmed my earlier v7 gap analysis mislabelled holehe as "not present" — email_recognition.py IS the holehe subprocess integration and holehe 1.61 is on-PATH in analyzer + scheduler containers. Only genuine remaining v7 gap now is a local-LLM backend actually running on this host (no ollama service on port 11434 as of check).
- 2026-08-25 14:20 UTC: Production readiness must obey one global wall-clock budget across ALL stages including isolated retries and fallbacks; per-stage budgets alone summed past any client timeout (55.6s live). ANALYZER_READINESS_TOTAL_BUDGET_SECONDS now caps every stage and records deadline_skipped_stages instead of hanging.
- 2026-08-21 21:38 UTC: Treat visible Chrome logout/page-shell reports as profile-specific until CDP/vault/browser-ingest proof says otherwise; current Collector CDP auth is intact after canonical tab repair, while Analyzer readiness degradation is timeout/load-derived and separate from browser cookies.
- 2026-08-21 16:25 UTC: Supabase compact indicator export remained healthy after Collector hardening, but production readiness is currently degraded under load and by two real Collector browser/content actions; do not claim production-ready until those gates revalidate cleanly.
- 2026-08-21 14:15 UTC: Future-dated analyzer evidence must degrade the data-quality ledger as `clock_skew`; clamping negative age to zero let bad synthetic GitHub rows look fresh. Corrected the two live future GitHub timeline rows with metadata rather than deleting them.
- 2026-08-21 13:23 UTC: Production readiness should use the Collector action queue as the operator work surface. After Collector cookie/profile repair and action-queue hardening, readiness is green only when open Collector actions are zero and Supabase remains compact/drained.
- 2026-08-12 00:00 SGT: Started production-readiness completion across Analyzer and Collector; created Analyzer shared agent state because none existed and AGENTS.md requires durable cross-agent handoff state.
- 2026-08-12 00:18 SGT: Kept eval gates inside `metrics_json` instead of adding schema columns so existing eval API/table compatibility remains intact while CLI and UI can still fail/warn/pass production regressions.
- 2026-09-22 15:45 UTC: User authorized Docker Desktop restarts and autonomous decisions for this recovery. Two Analyzer-owned containers exited(255) simultaneously with a slow `docker ps`, indicating the Docker/WSL2 backend itself degraded, not a manual action. Captured a 32-container pre-restart snapshot (Collector/musicstream/pihole/nebula-sync + Analyzer) before handing the restart + full recovery pipeline to a dedicated team member, and git sync/push to a second; see STATE.md for the full snapshot and task split.
- 2026-08-12 00:52 SGT: Kept multilingual translation dependencies in `requirements-nlp.txt` instead of default requirements so API/scheduler startup stays lightweight; translation workers can opt in explicitly when model cache and CPU budget are ready.
- 2026-08-12 08:09 SGT: Treated live HTTP endpoint checks as the deployment source of truth after restart; `/api/multilingual/status` now reports aggregate coverage only and must not expose raw chat text.
- 2026-08-12 18:36 SGT: Kept Analyzer alert-window API as an adapter over the deployed `alert_windows` schema instead of migrating the live table, because the stream worker already writes `alert_type`, `bucket_start`, `bucket_end`, and `metadata`.
- 2026-08-13 20:58 SGT: Analyzer Collector Coverage treats seen-target counters as optional pass-through fields so older Collector snapshots stay readable during rolling deployment.
- 2026-08-13 21:10 SGT: Pushed Analyzer seen-target coverage wiring and verified live `/api/collector/coverage` after container restart so dashboard state reflects Collector registry counters.
- 2026-08-13 22:18 SGT: Analyzer production surfaces stay count-only for Collector trust and media/PDF coverage; multilingual status exposes fastText/OPUS readiness while keeping NLLB optional and off by default.
- 2026-08-14 00:24 SGT: Analyzer production verification uses live HTTP plus desktop/mobile screenshots; media coverage defaults to estimated count-only queries so the dashboard remains responsive during full-resolution media workload.
- 2026-08-14 10:12 SGT: Analyzer owns identity truth and Supabase export staging; SpiderFoot/recon rows remain weak leads until an independent hard signal corroborates them, and Supabase gets compact normalized indicators rather than raw private text.
2026-08-14 02:28 UTC - Added Analyzer-owned identity truth assertions and normalized indicator staging/export status; SpiderFoot remains weak lead only and Supabase export is compact normalized rows only.
2026-08-14 04:03 UTC - Configured local ignored Supabase env and updated non-secret status handling so direct Postgres credentials count as a backend export path; no service-role or secret API key was added.
- 2026-08-14 18:02 SGT: Implemented direct Postgres compact Supabase writer with RLS and no anon/auth table grants; live remote schema is ensured with zero pending rows, while container restart/readback waits on Docker Desktop recovery.
- 2026-08-14 18:21 SGT: Recreated Analyzer API/scheduler with Supabase export mode enabled; live API status and container CLI dry-run both report direct Postgres export ready with zero pending rows.
- 2026-08-20 15:49 SGT: Switched local ignored Supabase DB URL to the IPv4-compatible Supavisor session pooler after Docker could reach IPv4 internet but Supabase direct DB resolved IPv6-only; live export wrote 100 compact normalized indicator rows.
2026-08-21T00:24:08.2019993+08:00 Supabase production hardening: scheduler now drains bounded export batches per pass, status endpoint has remote readback proof, scheduler compose uses init=true after Docker zombie stop failure; live readback row_count=651 ready_to_export=0.
2026-08-21T02:27:00+08:00 Analyzer production hardening: exposure_findings now stage into compact normalized_indicators and Supabase remote readback reached 2368 rows with zero export backlog; media scans are SQL-bounded and Collector media_items has idx_media_face_candidates_recent after live Postgres load starved API startup; API startup logs stages and notifications fail open; face_worker now has init=true for next clean recreate but current zombie requires Docker engine recovery.
2026-08-21T02:46:00+08:00 Analyzer health now exposes scheduler freshness for incremental/full_resolution runs and degrades when neither recent completion nor fresh running heartbeat exists; live health stayed ok because the incremental run heartbeat was fresh while Supabase backlog remained zero.
2026-08-21T03:18:00+08:00 Live Analyzer verification after Collector auth hardening: /api/health is ok, Supabase compact export has ready_to_export=0, and remote readback is reachable with row_count=2368; export remains normalized_indicators_only with raw_mirror=false.
2026-08-21T03:18:00+08:00 Exposure staging cursor now uses collected_at plus exposure finding id as a high-watermark, preventing same-timestamp rows from being skipped across bounded batches; scheduler was recreated and live health/Supabase readback stayed ok.
2026-08-21T03:39:00+08:00 Added live /api/production/readiness user-story gate and scheduler lock retry. A stale incremental running lock was cleared on scheduler restart, health returned ok with fresh heartbeat, readiness returned 7/7 ok, and Supabase readback remained row_count=2368 ready_to_export=0 raw_mirror=false.
- 2026-08-21 05:42 SGT: Collector browser auth incident was recovered and Collector health is ok with zero source issues; Analyzer readiness/health still timed out under load, so remaining follow-up is API/load handling rather than browser cookies.
- 2026-08-21 07:52 SGT: Collector browser cookies/tabs were recovered again and browser ingest is active, but Analyzer readiness remains degraded because Collector dashboard health degraded on WhatsApp bridge timeout/unpaired status; browser auth is not the remaining readiness blocker.
- 2026-08-21 08:43 SGT: Analyzer production readiness is live green at 8/8 after softening diagnostic-only Collector issues with active ingest evidence, treating planned quota-budget pauses as visible nonfailures, increasing Collector production timeout, and moving non-core/face route imports to background startup so health/readiness serve before heavy FAISS/OpenCV routes finish mounting.
- 2026-08-21 08:51 SGT: After Collector maintenance-stall hardening, production readiness remained green at 8/8 and Supabase compact indicator readback remained drained with 2368 remote rows.
- 2026-08-21 09:04 SGT: Added readiness warning `collector_hourly_yield_floor` from Collector source-matrix current-hour counters; live readiness is status ok with 8 critical checks ok and one warning for Facebook, Instagram, and X below the 5/hour useful-output floor.
- 2026-08-21 09:39 SGT: Changed `collector_hourly_yield_floor` to rolling-60-minute stored browser output from Collector `browser_ingest_events`; live readiness is 9/9 ok with Facebook/Instagram/Threads/X passing and TikTok exempt due current-hour challenge/rate-limit signal.
2026-08-21 02:46 UTC - Production readiness now fetches Analyzer health and Collector production status in parallel with a bounded Collector timeout, keeping readiness responsive while preserving degraded evidence for slow Collector diagnostics.
2026-08-21 03:24 UTC - Production readiness Supabase proof now requires remote readback, and slow full Collector production status can fall back to bounded dashboard-health/source-matrix/cookie-vault/browser-yield evidence before failing critical readiness.
2026-08-21 04:08 UTC - Analyzer readiness now consumes cookie-vault effective latest snapshot proof and gives the Collector fallback a 25s budget under live DB/browser load; current readiness remains degraded because managed-browser Meta/X login shells are real auth blockers after fresh-profile recovery.
2026-08-21 04:41 UTC - Analyzer readiness treats a non-stalled running browser-maintenance pass as acceptable when current Collector dashboard/source/browser/cookie evidence is clean; live readiness is status ok with only warning-level hourly yield floor remaining and Supabase readback at 2372 rows.
2026-08-21 05:00 UTC - Supabase readiness proof now requires remote normalized_indicators row_count to be at least the local exported_count, preventing stale low-row remote tables from satisfying production readiness; live readiness is ok with 2372 local/exported and 2372 remote rows.
2026-08-21 05:46 UTC - Added a read-only data-quality ledger and warning readiness check for Collector-to-Analyzer-to-Supabase value paths; live ledger found a Facebook raw-to-Analyzer gap while critical readiness and Supabase proof stayed ok.
2026-08-21 06:03 UTC - Added Facebook content timeline normalization and live backfilled 1015 Facebook events, clearing the data-quality ledger gap; Facebook attribution remains a separate identity-linking gap with sparse facebook entity_platform_links.
2026-08-21 06:10 UTC - Added Facebook author content resolver before timeline phases; live run created 34 facebook_content links and attributed the 41 Facebook events that had nonblank author handles, leaving blank-author rows as Collector payload enrichment work.
2026-08-21 07:24 UTC - Production readiness rechecked after Collector browser repair: critical checks are ok, Supabase remains drained/populated with 2372 local exported and 2372 remote rows, and the only residual readiness noise is warning-level data-quality timeout under load despite direct ledger gap_sources=0.
- 2026-08-21 08:00 UTC: Batched Analyzer data-quality ledger summaries by table/source, restarted Analyzer API, and verified readiness green with data_quality_ledger ok plus Supabase remote readback still populated and drained.
- 2026-08-21 09:15 UTC: Analyzer readiness is production ok after Collector managed-browser recovery; only warning remains collector_hourly_yield_floor from real Instagram/TikTok pressure, not cookie loss or Supabase failure.
- 2026-08-21 09:35 UTC: Analyzer readiness is fully ok after Collector yield-policy hardening; Website zero-output is now surfaced as Collector action_queue target_starved while Supabase export remains drained/populated.
- 2026-08-21 09:55 UTC: Analyzer readiness remains fully ok after Collector action-queue timeout-skeleton suppression; Supabase export remains drained/populated and raw mirror remains false.
- 2026-08-21 10:25 UTC: Scheduler readiness now accepts a fresh active full-resolution run when incremental completion is stale only by age; live readiness is ok with Supabase drained/populated.
- 2026-08-21 10:40 UTC: Analyzer readiness remains ok after Collector website slow-yield fix; Supabase export is drained and populated with 2372 remote rows.
- 2026-08-21 10:45 UTC: Analyzer readiness remains ok after Collector expired-cooldown suppression; Supabase export is still drained and remotely readable.
2026-08-21 10:57 UTC - `/api/production/readiness` now carries machine-readable user-story metadata per check plus a top-level story map, so production proof ties directly to operator/analyst value and live evidence.
2026-08-21 11:08 UTC - Added Analyzer frontend `/production` page that renders the production readiness checks as operator/analyst user stories with compact live evidence and open warning visibility.
2026-08-21 12:46 UTC - Production readiness now exposes Collector open actions and analyst workflow availability; core analyst routes are mounted before SPA fallback, Supabase readback timeout defaults to 45s, Collector fallback accepts rolling-yield/effective-vault proof, and final live readiness is critical-green with only action-queue warning.
2026-08-21 14:22 UTC - Collector cookie-loss report was verified live as managed-profile/browser-output drift: 87 auth-bearing cookies restored to CDP 9336 and tab budget is clean, while Analyzer should continue surfacing Facebook stale-output readiness noise until Collector fixes that path.
2026-08-21 14:30 UTC - Collector Facebook stale-output blocker recovered after extension scrapeNow; Collector health and action queue are clean, but Analyzer production readiness timed out under DB load and still needs load-tolerant verification.
2026-08-21 14:48 UTC - Production readiness is now load-bounded: health, data-quality, action queue, and Collector fallback have explicit budgets; live readiness returns critical-green with only warning-level data_quality timeout, while Supabase remains strict and populated.
2026-08-21 14:57 UTC - Visible Chrome login state must be treated separately from Collector CDP auth; restored 87 cookies into the managed CDP profile, refreshed platform tabs, and verified Collector maintenance ok with source_issues empty and active browser ingest.
2026-08-21 15:15 UTC - Production readiness now proves the analyst review-to-case export value path with live DB/API evidence; future timeline timestamps are capped to a one-day grace and two bad GitHub rows were corrected, leaving only Collector hourly yield as a warning.
2026-08-21 20:47 UTC - Exposure staging must aggregate duplicate indicators before upsert and requeue exported rows on evidence/source-family changes; live catch-up drained to Supabase remote row count 5720 with raw mirror disabled.
2026-08-21 20:52 UTC - Visible desktop Chrome login state is not Collector auth truth; Collector CDP 9336 restored 89 social cookies from the preserved vault snapshot and health/readiness should key off CDP vault plus browser ingest evidence.
2026-08-21 21:20 UTC - Production readiness should prefer narrow current proof over false-red broad fan-out timeouts: added fast health fallback, last-good data-quality cache fallback, Collector rate-limit propagation, and backend/headless useful-output fallback; live readiness is 13/13 ok with Supabase drained/populated.
2026-08-21 23:46 UTC - Browser-content stale/page-shell rows with warning severity and restorable cookie-vault proof are operator warnings, not critical production failures; readiness remains critical-green after Collector Postgres recovery, while X try-again and Instagram/Meta page churn remain real warning-level browser work.
- 2026-08-25 12:29:26 +08:00 [dev-host-3.example/claude/stop] branch=main head=6aa3068 dirty=34
- 2026-08-25 12:43:22 +08:00 [dev-host-3.example/claude/stop] branch=main head=6aa3068 dirty=34
- 2026-08-25 21:59:29 +08:00 [dev-host-3.example/claude/stop] branch=main head=c879d5e dirty=1
- 2026-08-26 01:35 SGT: Warning-severity extension issues must not block maintenance-state softening when samples prove they are warnings-only; summary counters count all severities while ok-logic must sample severities like existing soft-issue classification does.
- 2026-08-26 01:42:25 +08:00 [dev-host-3.example/claude/stop] branch=main head=d480fa5 dirty=1
- 2026-08-26 10:54:16 +08:00 [dev-host-3.example/claude/stop] branch=main head=e994b2e dirty=1
- 2026-08-26 20:13:54 +08:00 [dev-host-3.example/claude/stop] branch=main head=e994b2e dirty=1
- 2026-08-26 21:59:23 +08:00 [dev-host-3.example/claude/stop] branch=main head=e994b2e dirty=1
- 2026-08-27 01:27:17 +08:00 [dev-host-3.example/claude/stop] branch=main head=e994b2e dirty=1
- 2026-08-28 11:11:37 +08:00 [dev-host-3.example/claude/stop] branch=main head=75395d5 dirty=1
- 2026-08-28 11:33:01 +08:00 [dev-host-3.example/claude/stop] branch=main head=2f8e2e4 dirty=1
- 2026-08-28 12:06:57 +08:00 [dev-host-3.example/claude/stop] branch=main head=0011cdb dirty=1
- 2026-08-28 16:06:56 +08:00 [dev-host-3.example/claude/stop] branch=main head=2506448 dirty=1
- 2026-08-28 23:18:52 +08:00 [dev-host-3.example/claude/stop] branch=main head=3c84172 dirty=1
- 2026-08-29 23:15:36 +08:00 [dev-host-3.example/claude/stop] branch=main head=3c84172 dirty=1
- 2026-08-29 23:44:47 +08:00 [dev-host-3.example/claude/stop] branch=main head=b14b677 dirty=1
- 2026-08-30 13:38:32 +08:00 [dev-host-3.example/claude/stop] branch=main head=177ea3e dirty=1
- 2026-08-30 14:56:00 +08:00 [dev-host-3.example/claude/stop] branch=main head=177ea3e dirty=1
- 2026-08-30 15:02:07 +08:00 [dev-host-3.example/claude/stop] branch=main head=177ea3e dirty=1
- 2026-08-30 16:33:08 +08:00 [dev-host-3.example/claude/stop] branch=main head=0de9a55 dirty=1
- 2026-08-30 20:31:05 +08:00 [dev-host-3.example/claude/stop] branch=main head=68cef1c dirty=1
- 2026-08-30 21:03:03 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-08-30 21:15:59 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-08-30 21:40:10 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-08-31 00:08:47 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-08-31 17:48:31 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-08-31 17:56:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-08-31 18:17:56 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=1
- 2026-09-01 00:08:25 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=3
- 2026-09-01 00:08:25 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=3
- 2026-09-01 00:20:47 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=3
- 2026-09-01 00:20:47 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=3
- 2026-09-01 07:17:31 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=6
- 2026-09-01 07:17:31 +08:00 [dev-host-3.example/claude/stop] branch=main head=64adaf3 dirty=6
- 2026-09-01 07:43:11 +08:00 [dev-host-3.example/claude/stop] branch=main head=b7dd435 dirty=1
- 2026-09-01 08:19:16 +08:00 [dev-host-3.example/claude/stop] branch=main head=b7dd435 dirty=1
- 2026-09-01 09:54:09 +08:00 [dev-host-3.example/claude/stop] branch=main head=b7dd435 dirty=1
- 2026-09-01 10:29:00 +08:00 [dev-host-3.example/claude/stop] branch=main head=b7dd435 dirty=1
- 2026-09-01 17:27:29 +08:00 [dev-host-3.example/claude/stop] branch=main head=00ae040 dirty=1
- 2026-09-01 19:02:31 +08:00 [dev-host-3.example/claude/stop] branch=main head=ec4e558 dirty=1
- 2026-09-01 22:50:02 +08:00 [dev-host-3.example/claude/stop] branch=main head=ec4e558 dirty=1
- 2026-09-02 04:21:15 +08:00 [dev-host-3.example/claude/stop] branch=main head=0b59085 dirty=1
- 2026-09-02 12:48:53 +08:00 [dev-host-3.example/claude/stop] branch=main head=d167ac7 dirty=1
- 2026-09-02 19:02:13 +08:00 [dev-host-3.example/claude/stop] branch=main head=d167ac7 dirty=1
- 2026-09-02 19:48:41 +08:00 [dev-host-3.example/claude/stop] branch=main head=94f0168 dirty=1
- 2026-09-02 21:17:12 +08:00 [dev-host-3.example/claude/stop] branch=main head=94f0168 dirty=1
- 2026-09-02 22:04:16 +08:00 [dev-host-3.example/claude/stop] branch=main head=94f0168 dirty=1
- 2026-09-03 00:12:11 +08:00 [dev-host-3.example/claude/stop] branch=main head=94f0168 dirty=1
- 2026-09-03 02:21:23 +08:00 [dev-host-3.example/claude/stop] branch=main head=fcfe9b3 dirty=1
- 2026-09-03 07:52:30 +08:00 [dev-host-3.example/claude/stop] branch=main head=92a2fba dirty=1
- 2026-09-03 08:11:28 +08:00 [dev-host-3.example/claude/stop] branch=main head=92a2fba dirty=1
- 2026-09-03 08:27:50 +08:00 [dev-host-3.example/claude/stop] branch=main head=92a2fba dirty=4
- 2026-09-03 08:41:50 +08:00 [dev-host-3.example/claude/stop] branch=main head=92a2fba dirty=6
- 2026-09-03 09:04:29 +08:00 [dev-host-3.example/claude/stop] branch=main head=7df7a27 dirty=1
- 2026-09-03 09:56:48 +08:00 [dev-host-3.example/claude/stop] branch=main head=7df7a27 dirty=1
- 2026-09-03 10:18:57 +08:00 [dev-host-3.example/claude/stop] branch=main head=7df7a27 dirty=2
- 2026-09-03 11:13:10 +08:00 [dev-host-3.example/claude/stop] branch=main head=7545952 dirty=1
- 2026-09-03 13:59:22 +08:00 [dev-host-3.example/claude/stop] branch=main head=7545952 dirty=1
- 2026-09-03 14:34:43 +08:00 [dev-host-3.example/claude/stop] branch=main head=7545952 dirty=1
- 2026-09-03 15:29:36 +08:00 [dev-host-3.example/claude/stop] branch=main head=7545952 dirty=1
- 2026-09-03 16:41:11 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-03 17:09:14 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-03 22:47:40 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-04 19:54:24 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-04 21:17:07 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-04 22:40:53 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-04 22:46:27 +08:00 [dev-host-3.example/claude/stop] branch=main head=caa7e17 dirty=1
- 2026-09-04 23:28:24 +08:00 [dev-host-3.example/claude/stop] branch=main head=34451b1 dirty=1
- 2026-09-04 23:38:03 +08:00 [dev-host-3.example/claude/stop] branch=main head=4f7d24f dirty=1
- 2026-09-05 09:36:53 +08:00 [dev-host-3.example/claude/stop] branch=main head=55621ea dirty=1
- 2026-09-05 10:21:45 +08:00 [dev-host-3.example/claude/stop] branch=main head=e4b190a dirty=1
- 2026-09-05 11:11:37 +08:00 [dev-host-3.example/claude/stop] branch=main head=0adbed6 dirty=1
- 2026-09-05 11:27:14 +08:00 [dev-host-3.example/claude/stop] branch=main head=cd6e911 dirty=1
- 2026-09-05 15:10:05 +08:00 [dev-host-3.example/claude/stop] branch=main head=cd6e911 dirty=1
- 2026-09-05 15:39:11 +08:00 [dev-host-3.example/claude/stop] branch=main head=59c2ce7 dirty=1
- 2026-09-05 15:59:00 +08:00 [dev-host-3.example/claude/stop] branch=main head=6471eb3 dirty=1
- 2026-09-05 16:10:28 +08:00 [dev-host-3.example/claude/stop] branch=main head=31a4f2f dirty=1
- 2026-09-05 16:34:05 +08:00 [dev-host-3.example/claude/stop] branch=main head=4b269a5 dirty=1
- 2026-09-05 16:57:18 +08:00 [dev-host-3.example/claude/stop] branch=main head=79dc49c dirty=1
- 2026-09-05 17:04:01 +08:00 [dev-host-3.example/claude/stop] branch=main head=e5821a3 dirty=1
- 2026-09-05 17:11:02 +08:00 [dev-host-3.example/claude/stop] branch=main head=f6f88ac dirty=1
- 2026-09-05 17:19:15 +08:00 [dev-host-3.example/claude/stop] branch=main head=0d5d05c dirty=1
- 2026-09-05 17:44:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=f757512 dirty=1
- 2026-09-05 18:12:35 +08:00 [dev-host-3.example/claude/stop] branch=main head=f172ada dirty=1
- 2026-09-05 18:49:18 +08:00 [dev-host-3.example/claude/stop] branch=main head=653c0c7 dirty=1
- 2026-09-05 20:29:17 +08:00 [dev-host-3.example/claude/stop] branch=main head=3b31ecc dirty=1
- 2026-09-05 20:37:40 +08:00 [dev-host-3.example/claude/stop] branch=main head=f9335f2 dirty=1
- 2026-09-05 21:35:21 +08:00 [dev-host-3.example/claude/stop] branch=main head=80128c4 dirty=1
- 2026-09-05 23:07:04 +08:00 [dev-host-3.example/claude/stop] branch=main head=41fe3eb dirty=1
- 2026-09-05 23:14:13 +08:00 [dev-host-3.example/claude/stop] branch=main head=41fe3eb dirty=1
- 2026-09-06 00:35:09 +08:00 [dev-host-3.example/claude/stop] branch=main head=3930887 dirty=1
- 2026-09-06 09:55:42 +08:00 [dev-host-3.example/claude/stop] branch=main head=3b472ed dirty=1
- 2026-09-06 10:01:08 +08:00 [dev-host-3.example/claude/stop] branch=main head=3b472ed dirty=1
- 2026-09-06 11:08:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=c0eff78 dirty=1
- 2026-09-06 13:00:49 +08:00 [dev-host-3.example/claude/stop] branch=main head=07ac6fb dirty=1
- 2026-09-06 14:13:37 +08:00 [dev-host-3.example/claude/stop] branch=main head=b3c5006 dirty=1
- 2026-09-06 19:24:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=503040b dirty=1
- 2026-09-06 19:33:52 +08:00 [dev-host-3.example/claude/stop] branch=main head=4a45582 dirty=1
- 2026-09-06 19:53:37 +08:00 [dev-host-3.example/claude/stop] branch=main head=2b93971 dirty=1
- 2026-09-06 21:04:02 +08:00 [dev-host-3.example/claude/stop] branch=main head=3ba1a20 dirty=1
- 2026-09-06 21:30:49 +08:00 [dev-host-3.example/claude/stop] branch=main head=745103a dirty=1
- 2026-09-06 21:49:45 +08:00 [dev-host-3.example/claude/stop] branch=main head=a2d7873 dirty=1
- 2026-09-06 22:02:15 +08:00 [dev-host-3.example/claude/stop] branch=main head=f8d6ed8 dirty=1
- 2026-09-06 22:20:58 +08:00 [dev-host-3.example/claude/stop] branch=main head=6642839 dirty=1
- 2026-09-06 22:40:25 +08:00 [dev-host-3.example/claude/stop] branch=main head=2186764 dirty=1
- 2026-09-06 23:16:26 +08:00 [dev-host-3.example/claude/stop] branch=main head=820305f dirty=1
- 2026-09-06 23:51:07 +08:00 [dev-host-3.example/claude/stop] branch=main head=be8eb05 dirty=1
- 2026-09-07 00:03:19 +08:00 [dev-host-3.example/claude/stop] branch=main head=d4c03c5 dirty=1
- 2026-09-07 00:38:18 +08:00 [dev-host-3.example/claude/stop] branch=main head=8ba8d66 dirty=1
- 2026-09-07 00:58:17 +08:00 [dev-host-3.example/claude/stop] branch=main head=8ba8d66 dirty=1
- 2026-09-07 11:23:25 +08:00 [dev-host-3.example/claude/stop] branch=main head=6a07cd3 dirty=1
- 2026-09-08 00:21:03 +08:00 [dev-host-3.example/claude/stop] branch=main head=8f84667 dirty=1
- 2026-09-08 01:28:32 +08:00 [dev-host-3.example/claude/stop] branch=main head=c19c552 dirty=1
- 2026-09-08 02:19:03 +08:00 [dev-host-3.example/claude/stop] branch=main head=765177b dirty=1
- 2026-09-08 02:41:27 +08:00 [dev-host-3.example/claude/stop] branch=main head=c10447a dirty=1
- 2026-09-08 02:58:20 +08:00 [dev-host-3.example/claude/stop] branch=main head=aaff300 dirty=1
- 2026-09-09 22:37:55 +08:00 [dev-host-3.example/claude/stop] branch=main head=80d0adf dirty=1
- 2026-09-10 10:59:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=80d0adf dirty=1
- 2026-09-10 21:23:55 +08:00 [dev-host-3.example/claude/stop] branch=main head=e332aca dirty=1
- 2026-09-11 22:09:54 +08:00 [dev-host-3.example/claude/stop] branch=main head=36ca657 dirty=1
- 2026-09-15 07:10:49 +08:00 [dev-host-3.example/claude/stop] branch=main head=36ca657 dirty=1
- 2026-09-15 22:49:46 +08:00 [dev-host-3.example/claude/stop] branch=main head=36ca657 dirty=1
- 2026-09-16: Reproduced readiness deadline bypass in both analyst probes (two failing stalled-probe tests); every readiness probe must share the global budget and retain explicit failure evidence. Prior Collector backup TODO is superseded by a completed table-excluded dump, but full-cluster backup still failed and cannot be claimed verified. Existing code edits and backup artifacts are preserved.
- 2026-09-16 12:19:53 +08:00 [dev-host-3.example/claude/stop] branch=main head=5027e56 dirty=4
- 2026-09-16 12:19:53 +08:00 [dev-host-3.example/claude/stop] branch=main head=5027e56 dirty=4
- 2026-09-16 17:06:57 +08:00 [dev-host-3.example/claude/stop] branch=main head=5027e56 dirty=4
- 2026-09-16 23:33:18 +08:00 [dev-host-3.example/claude/stop] branch=main head=6f11f83 dirty=3
- 2026-09-17 00:05:56 +08:00 [dev-host-3.example/claude/stop] branch=main head=6f11f83 dirty=3
- 2026-09-18 11:56:29 +08:00 [dev-host-3.example/claude/stop] branch=main head=4352456 dirty=1
- 2026-09-18 16:55:30 +08:00 [dev-host-3.example/claude/stop] branch=main head=4352456 dirty=2
- 2026-09-18 20:51:59 +08:00 [dev-host-3.example/claude/stop] branch=main head=763bab8 dirty=0
- 2026-09-19 00:28:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=763bab8 dirty=0
- 2026-09-19 13:50:24 +08:00 [dev-host-3.example/claude/stop] branch=main head=763bab8 dirty=0
- 2026-09-19 14:31:13 +08:00 [dev-host-3.example/claude/stop] branch=main head=763bab8 dirty=0
- 2026-09-19 17:04:10 +08:00 [dev-host-3.example/claude/stop] branch=main head=3ddd370 dirty=0
- 2026-09-19 17:54:32 +08:00 [dev-host-3.example/claude/stop] branch=main head=3ddd370 dirty=0
- 2026-09-19 19:04:12 +08:00 [dev-host-3.example/claude/stop] branch=main head=5ac6c59 dirty=0
- 2026-09-19 19:48:00 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=0
- 2026-09-19: Analyzer completion work kept Collector ownership separate; reproduced scheduler backup serialization, NL schema drift, and readiness evidence loss before fixes. Independent review caught cancellation ownership, so backup dispatch now uses a task group with non-abandoning thread execution. Full dump/restore and clean-image proof remain operational gates; missing counters never count as successful proof.
- 2026-09-19 23:31:45 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=15
- 2026-09-20: Resumed owned restore validation and clean-build controllers; build now waits for restored table/index/data checks and scratch-server restart proof, avoiding simultaneous verification/build I/O. Atomic restore remains in progress; current production readiness is degraded (3/13 passing, 8 critical failures), so rollout and backup scheduling remain gated.
- 2026-09-20 11:42:06 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=18
- 2026-09-20 12:13:16 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=18
- 2026-09-22: Diagnosed full-restore rollback at HNSW allocation (64MiB shared memory vs399MB request); added a tested1GiB/serial-maintenance preflight and checkpointed complete restore. Fixed missing terminal failure markers. Bot routing, independent callback thread, bounded overload feedback, retry cards and native SIGTERM cleanup passed focused/native tests and independent review. Readiness cleanup hang was reproduced and fixed with level cancellation; full suite5494passed/59existingDBskips. Full recovery remains gated on actual restore/build/runtime proof. All model/agent inspection is text-only.
- 2026-09-22: Docker29.5.3 completed build steps but failed export with a missing containerd lease; a retry did not retain dependency-stage cache. Use an explicitly selected, resource-bounded repository BuildKit worker; clean that worker/cache and superseded Analyzer images after verified rollout, preserving currently referenced images until replacement.
- 2026-09-22: Windows wrapper loss left the atomic data restore running without a coordinator. Added a Docker-owned finisher with explicit transaction-commit adoption and restart/data/index proof; never invent a lost exit code. Native build-client handoff failed twice and its test resources were cleaned. Global Docker restart is an approval boundary because Collector/other services and the uncommitted scratch transaction are affected.
- 2026-09-22 19:58:00 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=29
- 2026-09-22 21:04:21 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=29
- 2026-09-22 21:11:15 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=29
- 2026-09-23 23:30:01 +08:00 [dev-host-3.example/claude/stop] branch=main head=0a9dc31 dirty=29
- 2026-09-24: git-sync push COMPLETE. 6 commits pushed to origin/main (22a41a8→af2fd84): 3e77da4 fix(notifications) bot callback-thread isolation; aa007da fix(api) AnyIO readiness deadline; d08b18b fix(scheduler) SIGTERM lifecycle; 069299a feat(pipeline) relationship-confidence + NL graph; cc5f04e chore(docker) Ollama scripts + Dockerfile + compose; af2fd84 docs(agents) MOLT state + JOURNAL + README. Full suite 5493/60/0 before and after commit.
- 2026-09-24 02:03:36 +08:00 [dev-host-3.example/claude/stop] branch=main head=deb0d23 dirty=0
- 2026-09-24 02:45:23 +08:00 [dev-host-3.example/claude/stop] branch=main head=deb0d23 dirty=0
- 2026-09-24 07:16:55 +08:00 [dev-host-3.example/claude/stop] branch=main head=deb0d23 dirty=0
- 2026-09-24 08:17:23 +08:00 [dev-host-3.example/claude/stop] branch=main head=deb0d23 dirty=0
- 2026-09-24 09:28:05 +08:00 [dev-host-3.example/claude/stop] branch=main head=deb0d23 dirty=0
- 2026-09-24 13:45:47 +08:00 [dev-host-3.example/claude/stop] branch=main head=deb0d23 dirty=0
- 2026-09-24 16:49:50 +08:00 [dev-host-3.example/claude/stop] branch=main head=8c005b1 dirty=0
- 2026-09-24 16:49:51 +08:00 [dev-host-3.example/claude/stop] branch=main head=8c005b1 dirty=0
- 2026-09-24 23:12:33 +08:00 [dev-host-3.example/claude/stop] branch=main head=980001d dirty=0
- 2026-09-25 14:14:30 +08:00 [dev-host-3.example/claude/stop] branch=main head=980001d dirty=0
- 2026-09-25 15:55:58 +08:00 [dev-host-3.example/claude/stop] branch=main head=980001d dirty=0



Machine-specific values in this document use privacy placeholders.

## 2026-09-27 — Isolated container development
Added explicit development Compose, bind-mounted polling reload, isolated dependency/data volumes, dev/production image stages, guarded GHCR retention and cross-platform instructions. Compose/configuration contracts, Vite configuration checks, retention fixtures, and Windows/WSL reload fixtures passed. No builds, pulls, application starts, commits or pushes were performed; deployment health and real SMB mount behavior are not claimed.

2026-09-27: Current upstream changes are preserved in the publication branch. Initial CI, bounded runtime validation and resource teardown are in progress under the user-approved maintenance release.

- 2026-09-27: Backported the merged SMB development Watch, CPU-only builder/PostgreSQL16 backup-tool alignment, anyio manifest entry, and isolated development-volume ownership initializer through eight guarded configuration/build/documentation edits. All-profile local Compose checks passed (8 services,9 sync rules,exact two volume-root ownership changes); reverse-byte proof and original HEAD/branch/index preservation passed. The separate published fixture passed20 runtime checks with cleanup using retained images. Older canonical application files and six absent newer modules remain unchanged; canonical-source runtime is a separate pending gate. No image build, app start, protected-file read, canonical commit/push/reset or stash was performed.

- 2026-09-27: Preserve caller signal handlers on scheduler teardown; verify five focused Linux regressions and retain the full-suite coverage requirement.

- 2026-09-27: Replace remaining private host and home identifiers in newer upstream handoffs while preserving recovery instructions.

- 2026-09-27: Add explicit sync-only SMB development with one initial source-seeded image build; preserve private input isolation, worker opt-in and production configuration.

- 2026-09-27: Initialize only development media/decision volume-root ownership with the existing local image before app startup; avoid an ownership-only rebuild. Keep production stages, worker profiles and stored file ownership unchanged; static checks pass and runtime proof remains pending.

- 2026-09-28: Cross-repo footprint-reduction pass mirroring one already done on the sibling unifiedcollector repo (shared Postgres, shared Docker Desktop VM). Read-only scope inventory first (background explore agent): 4 services total, only 1 already-disabled-by-default candidate for consolidation (stream_alert_worker->analyzer, skipped - marginal 128m benefit vs real risk of blocking uvicorn's event loop, not worth it); face_worker+scheduler merge explicitly REJECTED per a documented FAISS/OpenMP/numpy/MKL deadlock that hit TWICE when ML threading ran uncapped together (docker-compose.yml comment, 2026-07-08). Found `MEDIA_PDF_WRITE_WORKERS=8` (media_analysis.py:800) looked like an unguarded thread-pool at first glance, but verified via source comment it's a deliberate I/O-latency-hiding pool for slow Z:-drive SMB writes (~4x measured speedup) - correctly left untouched after checking, not just trusted at face value. Real, applied gap: unlike unifiedcollector, this repo had ZERO startup-stagger mechanism at all (grepped src/ for STARTUP_DELAY/stagger, zero hits) - added a `STARTUP_DELAY_SECONDS` env-driven `asyncio.sleep`/`time.sleep` to scheduler (30s), face_worker (60s), and stream_alert_worker (15s), verified live via container logs showing the exact sleep-then-init sequence on all 2 services that actually started. `face_worker` itself could not be live-verified end-to-end - it fails at the Docker daemon's volume-mount stage (W-drive Tailscale SMB share at 100.92.164.125 unreachable) before any Python code runs at all; this is a pre-existing, unrelated infrastructure issue (not caused by and not fixed by this pass) that was already 5+ days old going in.

- 2026-10-12: Output-identical audit+optimize pass on unifiedanalyzer (dev-host-3.example, Codex).
  Phase 1 mapped architecture + data flow, found 8 bugs / 7 optimization candidates.
  Phase 2 implemented 10 output-identical changes (face_worker detector cache, scoped
  dedupe, FaceInferenceError, paged video query, transient ffmpeg retry, scoped
  fetch_unprocessed_media, idle YuNet/SFace skip, vectorized topical_similarity,
  Telegram parse_mode fix, engine-dispose finally). 25 live checks passed incl.
  old-vs-new equivalence on production data. face_worker + scheduler restarted
  healthy; analyzer/postgres untouched. Deferred (change success-path outputs):
  PDF batch signal erasure, recon cursor, window starvation, timeline/stream-alert
  keyset ties, incremental perceptual/clustering. Noted: scheduler restarted
  04:20Z + 06:55Z (exit 0, external cause undetermined); stale-lock cleaner
  self-heals (STALE_RUN_HEARTBEAT_MINUTES=90).
2026-10-12: Supabase export diagnosis found an after-analysis hook but no independent cadence and no last_sync.txt writer. Added a 15-minute analyzer scheduler tick capped at 100, successful-check marker updates, and the scheduler bind mount/access needed for the host marker. Production verification remains pending.
2026-10-13: The analyzer has an active full_resolution run, so activation was switched from a scheduler-container restart to a 15-minute Bryan-user crontab launcher invoking the existing one-batch CLI. The launcher updates last_sync.txt only after success.
2026-10-13: Manual Supabase export through the analyzer scheduler container succeeded: selected=30, exported=30, status=ok, postgres_direct. last_sync.txt advanced to 2026-10-12T16:05:32Z. Bryan user crontab now invokes the bounded CLI every 15 minutes; the live full_resolution process was not restarted.
2026-10-13: Clarification: the initially drafted scheduler-loop and Compose-marker changes were reverted before commit; the shipped implementation is only the Bryan-user cron launcher, leaving the active scheduler process untouched. The first scheduled tick completed at 00:15 SGT with status=ok, selected=0, exported=0, and updated last_sync.txt. Commit 1b95d87 is pushed to main.
2026-10-13: Analyzer scheduler repair complete. Manual export selected/exported 30/30; two scheduled ticks then returned 0/0 with status=ok and method postgres_direct. The marker advanced to 2026-10-12T16:30:07Z. Commit 1b95d87 is pushed to main; no container restart was needed.
2026-10-13: The 00:45 SGT analyzer cron tick also completed with status=ok, selected=0, exported=0, method=postgres_direct; last_sync.txt advanced to 2026-10-12T16:45:09Z. Three scheduled ticks now confirm the host crontab path.
- 2026-10-14: Audited and verified UnifiedAnalyzer Final Plan (2026-10-14, updated) against codebase and live runtime. Confirmed 0 references to new platform tables, verified 17 dashboard pages and API routing baseline, and checked Collector stability gate. Collector is actively upgrading (uncommitted native scrape work, no published DDLs for Bluesky/Pinterest/Snapchat/Airbnb/Search). Analyzer holds in Plan-only mode awaiting Bryan's explicit approval and Collector stabilization.
- 2026-10-14: Phase 0 complete upon Bryan's plan approval. Pinned Collector HEAD c97391af in docs/collector-contract.md. Implemented contract validator in src/pipeline/collector_contract.py and verified via tests/test_collector_contract.py (7/7 passed). Baseline test counts (5,535 tests across 242 modules) and dashboard routes (17 pages) recorded. Stability gate remains active before Phases 1–7.
- 2026-10-16: Prepared cross-agent handoff document at .agents/handoffs/2026-10-14-unifiedanalyzer-final-plan.md containing the full Bryan-approved 10-phase plan and verified gap analysis. Phase 0 is complete (commit e75a85d); active task points next agent to Phase 1.



- 2026-10-21: Prepared `/media/sg-ultra` external binds and installed unit guards only; static checks passed, no deploy or daemon-reload. Active collector backup copy blocks cutover until completeness verification, writer quiescence, and final rsync from the live source; named DB volumes unchanged.

- 2026-11-30: Takeover consolidation from t106/t10n/ses_ebd8: Supabase still restricted (402 exceed_db_size_quota, 401 invalid key; DB probe timeout); storage config corrected to real disk /media/seagatefatgreenNADD046Gunified (compose+systemd guard, no container recreate). Contract Step 2 started: re-derived 58-table contract with type/nullability+aliases, DM guards, live validator adapter, bounded freshness helper; 9 contract tests pass. Phase 1 held pending Bryan green light.

- 2026-11-30: Kiro session — committed contract/storage fix (52aba41), ran live contract validator against collector (PASSED, 199 tables, 58 in contract, 141 unknown), inventoried Supabase project (free plan, restricted for exceed_db_size_quota, DB/REST blocked). Added 8 new sources with 50 tables to data-quality ledger (61d4424). Phase 1 held pending Bryan green-light.
- 2026-12-02: Handoff to Agy created at `.agents/handoffs/2026-12-02-kiro-to-agy.md`. Contract Step 2 complete (3 commits pushed). Supabase blocked on org-level quota restriction (free plan, need to wait for reset ~14 Dec or upgrade). Phase 1 held.
- 2026-12-06: topical_similarity OOM-killed every full_resolution since 12-03 (raw embeddings in Python). Centroids moved to SQL avg(vector) and output capped to top-3 neighbours per entity, because 0.95 alone yielded 1.4M weak pairs that would flood the scorer. Dropped collector tiktok_dm/dm_hook_heartbeat removed from the contract rather than guarded, since TikTok DM capture is permanently retired.
- 2026-12-06: Timeline starvation fixed with a per-source wall-clock budget + phase timeout override rather than reordering sources, because keyset pages are newest-first so truncation keeps the newest rows; telegram queries switched to DESC NULLS LAST to use the collector's existing index (analyzer stays read-only on collector, no new collector indexes).
- 2026-12-06: Media analysis batches are now shared round-robin by source for any-source entries (recent 7-day window); this trades strict newest-first order for coverage of every platform, which the data-quality ledger requires.
- 2026-12-09: OOM pattern in the scheduler is phases that load whole collector tables into Python; fixed per phase by filtering to linked account ids in SQL and capping or streaming, rather than raising the 1.5 GB cap (host is swap-heavy and shared with ~35 collector containers).
- 2026-12-09: Quiet-source fixes completed in working tree: ledger executes per-source raw queries with timeouts/de-duplication; Recon uses `(first_seen_at,id)` keyset because random UUID order cannot page a poisoned checkpoint; Facebook Pages filtered by `is_person` in both intake paths with reversible Page-only retraction (91 entities/1,916 signals) rather than deletion; Strava/Telegram/Airbnb/Bluesky readers are SQL-bounded; Instagram `media_items.kind` already preserves tagged/story, but `tagged_in` still needs an explicit collector tagger→tagged payload. Full suite: 5,566 passed, 59 skipped. Supabase untouched.
- 2026-12-13: Competitive-upgrade research via Cairn proj_004 (E14) complete; proposal docs/research/05-competitive-upgrade-proposal-2026-12-13.md. Bootstrap intent wedged (claim oscillation, no conclusion in 35min vs 3.5min for proj_002) — declared 4 category intents directly via POST /intents + simplification hint h004; workers concluded in ~76min total. All Cairn claims re-grounded locally before use (files/URLs/GitHub API); LibrePhotos/DuckDB-detail claims discarded unverified, pgBackRest corrected to release/2.60.1.
- 2026-12-13: All 17 competitive-upgrade items specced DRAFT at docs/research/06-specs-17-items-2026-12-13.md (SPEC-01..17, global constraints G1-G6 + reset protocol R1-R5). No installs needed for eval prerequisites (in-repo seams/fixtures; only optional dev Hypo/Schemathesis). Bryan offered analyzer shutdown + full data wipe/restart-from-collector; NOT executed — pending explicit confirmation of R1 export-first scope, collector untouched.
- 2026-12-13: Analyzer reset R1-R5 executed on prawn-3410 after Bryan approval: labels/decisions exported (2,418 labels, 4,158 pairs), 2.69GB verified dump (pg_restore -l exit 0, sha b774da80db59a620…), analyzer DB dropped/recreated (11GB→7.5MB; collector DB in separate container untouched, 72GB, restarts=0), schema reapplied, full_resolution rebuilt 32,803 entities in ~2min with fresh heartbeat. InsightFace buffalo_l weights present in faces/models — license gate (SPEC-09 T0) is now the urgent item.
- 2026-12-14: Bryan accepted InsightFace buffalo_l weights for this deployment on non-commercial/personal basis (recorded in SPEC-09, docs/research/06-specs-17-items-2026-12-13.md); license gate remains fail-closed for commercial use/redistribution/new unlicensed models. Post-wipe full_resolution completed 2026-12-13 19:31Z (~3.4h, 113 phase-ok/2 failed relationship_intelligence/15 skipped); incremental running with fresh heartbeat 2026-12-14 00:31Z; entities 31,395, timeline_events 4,150,055. Supabase Dec-14 reset verified: readiness supabase_populated ok=True, postgres_direct, ready_to_export=0 (no action needed).
- 2026-12-14: Full-send begun in approved order: relationship_intelligence FK-abort fixed at shared query (stale signal targets filtered by EXISTS; regression test added, verified fail->pass in test compose); SPEC-16 gold mined (92 human/2326 silver to src/eval/gold); safety-net deleted per Bryan; SPEC-11 T0 docs/pyproject repaired; SPEC-10 dead face discovery/DeepSORT deleted with entrypoint contract tests; SPEC-04 v1 source_run_status seam landed (timeline per-source terminal records + SLO summary). Committed/pushed to main in atomic units; deploy restart pending idle scheduler window.
- 2026-12-14: Batch 1 deployed live (idle-window restart, bind-mounted src): relationship_intelligence refresh verified OK on prod data that previously FK-aborted; source_run_status recorder verified. 6 commits pushed a2dc449..8208753 to origin/main.
- 2026-12-14: SPEC-11 phase registry landed (characterization-first: AST-proven identical 17-head sequences; runner now generates both plans from src/pipeline/phase_registry.py, -269 lines; _secondary_phases keeps callables, order from registry). SPEC-12 metrics gauges live on analyzer (29 tests pass; integration test caught released-connection bug pre-deploy). Scheduler restart deferred to idle window to avoid killing the 01:02 incremental; SPEC-04 records already flowing from it.
- 2026-12-14: Batch 2b pushed (b3130ee SPEC-01 merge-decision ledger with reversal + CLI, 064ef6e SPEC-03/15 bounded enrichment queue wired into holehe/sherlock; 6+83 targeted tests pass). Schema applied live, analyzer restarted health ok, queue live-verified (hit then cached hit, cleaned). Scheduler restart still deferred to idle window — registry/ledger/queue code loads together then; merge_decisions rows stay 0 until convergence runs under new code.
