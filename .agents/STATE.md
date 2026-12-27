# CURRENT CROSS-REPO DRAFT (2026-12-19)
The shared vault migration and analyzer runtime plan is specified in
`unifiedcollector/.agents/tickets/2026-12-19-vault-runtime/`. Bryan approved
and authorized the exFAT 32 KiB staged migration; preserve only the
collector/analyzer vault trees and leave all services stopped after restoration.
Commit/push of prior tracked dirt passed. Vault staging is running with
consumers stopped. Offline runtime work has an exact content-fingerprint
calibration cache and a batched graph-metadata writer (`aa1dfa1`); 49 focused
tests pass. The disposable DB applied schema successfully but its test image
lacks pytest/coverage, so that full run failed and was removed. Evidence
supports targeted phase gains, not a 10x end-to-end claim.

2026-12-21 update: the disposable compose test runner now has an isolated
test-only image and guarded two-database schema bootstrap (analyzer,
collector, facetracker), all torn down after use. Full run: 5742 passed,
2 failed, 1 skipped, coverage 52.80%; remaining failure is the stale
8-character callback-token assertion. Vault stage rsync remains in progress;
no services were restarted.

R1 baseline: `temporal_correlation` now exposes the original all-pairs
calculation as an exact oracle. A differential fixture covers all four
relation types and boundary windows; 32 focused temporal tests pass. Candidate
pruning now requires two shared active dates; dense/excessive indexes fall
back to the all-pairs oracle. On a deterministic 2,000-entity sparse-cluster
corpus the tuple-identical candidate run took 7.041s versus 43.444s baseline
(6.17x CPU); this is synthetic, not a production speed claim.

R2 graph persistence now reads existing metadata once and upserts bounded
500-row batches without changing graph-owned keys or unrelated metadata. A
501-node mocked persistence proof confirms one metadata read and batches of
500 plus 1; 13 focused graph tests pass.

R3 calibration cache proof: unchanged canonical labels hit the durable cache;
changing feature content invalidates it and reruns validation. The watchdog now
returns `cache_hit` for not-ready results too. Focused calibration tests:
39 passed.

R4 resolver is explicitly deferred: singleton name merging mutates candidates
as it traverses the full ordered pair set, and no frozen corpus plus
tuple-for-tuple oracle exists yet. Reusing the unrelated Phase-4.5 block index
would risk changing merge/review output.

R5 embedding batch selection is explicitly unchanged. A read-only,
network-disabled 512-title model benchmark produced identical vector bytes for
32/64/128, but 32 was fastest (78.9 vs 73.8 vs 67.4 titles/s). The requirement
now bounds `tokenizers` below 1.0: a fresh image had selected 1.0.0, which
lacks `Tokenizer.enable_truncation`; the rebuilt isolated image selected 0.23.3
and exercised the API. No end-to-end persistence configuration change was
made without an isolated ordering/idempotency/index proof.

# STATE — unifiedanalyzer (2026-12-16)

History through 2026-12-15 (Supabase recovery, Phase 0/1, analyzer reset,
SPEC batches 1-6, triage T00-T13) archived verbatim in
`.agents/handoffs/2026-12-16-state-archive.md` (pruned 2026-12-16, was 21KB).

## Standing decisions (Bryan)
- Supabase: $0-preserving, 1-week retention, 15-min host cron exporter.
  Populated OK since the ~14 Dec reset; do nothing unless readiness regresses.
- Storage: real disk path `/media/seagatefatgreenNADD046Gunified/...`, never `/media/sg-ultra`.
- All new collector tables are in Analyzer scope.
- Backups OFF (no-storage decision); `ANALYZER_DB_BACKUP_ENABLED=0`.
- buffalo_l/buffalo_m non-commercial use accepted 2026-12-14 (SPEC-09).

## Current live state (2026-12-16 ~04:15Z)
- Triage T00-T13 shipped+deployed 2026-12-15 (`64eadbb` recon scope,
  `84725e5` auth/hardening, `bcfc4a6` god-module splits + phase to_thread/RSS).
  Full no-DB suite then: 5646 passed/69 skipped/0 failed.
- `cc73c02` (2026-12-16): fix(resolver) Phase-4 IndexError on merged-away
  candidates. Scheduler restarted 03:10Z; full run `90ed5e03` started 03:11Z.
- Ledger 18/19 ok (only recon gap). WhatsApp QR paired 2026-12-15 (ledger ok).
- **Items 1-2 LIVE-PROVEN 2026-12-16:** scheduler had already restarted
  07:11Z (post-merge code); full run `5b04074b` completed 11:42Z with
  `resolve_entities ok 912s` (first Phase-5 persist since widening) and
  `media_pdf_text ok 403s` (no DataError repeat). Scheduler restarted 12:26Z
  for the telegram/whatsapp bump; restarted again with scheduler+analyzer
  after the hardening commit/push (running incremental superseded per
  prior pattern, delta-only redo).
- **Z: purge 2026-12-16:** all code/.env defaults now seagate paths
  (containers always overrode via compose); stray repo-local `Z:` tree
  (465M duplicate model, root-owned) removed — canonical copy verified on
  seagate. `FACE_STORAGE_ROOT` added to compose analyzer+face_worker.
  Legacy `Z:` stored paths still parse. Windows-only ps1 helpers in
  `docker/` intentionally keep Z: (they run on Windows hosts).

## 2026-12-16 leftovers triage (this batch)
1. **resolve_entities RESOLVED LIVE.** Was `skipped/TimeoutError` after 1565s
   in full runs (cancel trapped in the Phase 3-4.5 sync fuzzy stretch).
   Fix (`8c89a14`): registry timeout 3600, Phase 4 via `asyncio.to_thread`,
   per-iteration `asyncio.sleep(0)` yields. Full run `5b04074b` 2026-12-16:
   **ok 912s**, run completed — Phase-5 persist has landed.
2. **media_pdf_text DataError RESOLVED LIVE.** Lone surrogates from pypdf
   crashed the Postgres encode (5 recurrences, same syllabus PDF, Dec 14-16).
   Sanitized at extraction (`utf-8/replace`) + regression test. Run
   `5b04074b`: **ok 403s**. 2026-12-16: sanitize generalized to a shared
   `sanitize_pg_text` (media_common) applied at PDF + office + OCR extraction
   exits, with docx surrogate regression test.
3. **Recon orphan improving post-persist (bridge ticks, 1000 rows each):**
   2026-12-16 ticks orphaned 900 → 937 → 852 → 911, then **747** at 12:27Z
   (first tick after run `5b04074b` completed; platform_id hits 24 vs 3-8
   earlier, username 229). Batches are cursor windows, not identical sets —
   direction is improving since Phase-5 persist landed, backlog still large.
   Keep watching per-tick counters.
4. **CI verdict (PR #9, merged `2dc4057`):** Python Tests **5716 passed,
   1 skipped, 0 failed** incl. test-db integration — only red is the
   pre-existing 100% coverage gate at **52.45%** (11,327/23,820 missed,
   unchanged by this diff; same failure as 2026-09-27 runs). Main has no
   branch protection. Gate policy (fund DB seeding toward 100% vs lower
   fail-under) is Bryan's call. All other checks pass (CodeQL/Semgrep/
   Bandit/CodeScene). Fresh-context review of the diff: Ship.
5. **Group-graph timeouts bumped (2026-12-16, committed+pushed to main at
   Bryan's direction):** Dec-15 wedge
   phase was `telegram_group_graph` (sync block, no heartbeat). Needed
   duration now measured (14d): telegram ok-max 566s, whatsapp ok-max 574s,
   each clipped at the 600s cap 2x; run `5b04074b` telegram ok 466s.
   Registry timeout **1200** for both (2x measured max), loaded by the
   12:26Z scheduler restart. Confirm ok on next incremental/full runs.
   **Other five timeouts set 2026-12-16 (Bryan direction, committed+pushed):**
   media_phash **1200** (ok-max 557s, prompt 600s clips — same evidence class
   as group graphs). relationship_intelligence / content_embedding /
   graph_analytics / temporal_correlation **3600 probe tier** (full-mode
   never measured to completion; 14d skip deliveries 600–2656s; graph and
   temporal 0 ok in 14d). After the next full run, read true durations from
   `run_phase_status` and resize each cap from its measured number.
6. **Housekeeping:** STATE.md pruned (this file) + archived; `last_sync.txt`
   is an auto-updated timestamp left unstaged (pre-existing).

## Telegram command center redesign (shipped 2026-12-16)

- `feat(telegram)` commit: typed forum-topic routing (Operations, Alerts,
  Review, Digests) with legacy `TELEGRAM_THREAD_ID` fallback; compact ledger
  cards; `/help`; origin-topic command/callback replies. No API or schema
  change. Deployed 2026-12-17: the four forum topics (Operations, Alerts,
  Review queue, Digests) were created by the bot in the Prawn Hub group and
  their IDs set in the host `.env`; scheduler recreated 02:33Z with them and
  verified healthy with per-type resolution. `docker/docker-compose.yml` now
  also carries the same non-secret IDs as `${...:-default}` values (`.env`
  still wins), so a fresh checkout keeps routing even without the host file.
  Verified: 93 Telegram/merge tests
  + 22 merge-bot tests pass; locally `rapidfuzz` is absent, which blocks
  `test_transient_error_suppression.py` and scheduler-import test modules
  (pre-existing env issue, unrelated).
- 2026-12-17 follow-up (`feat(telegram)`): no pinned messages anywhere (the
  one old pin was removed), merge-card evidence rendered as readable labels,
  and emoji/contact decorations stripped before name fuzzy matching (merges
  remain manual, no-auto-merge policy unchanged). All per-source forum topics
  renamed to proper case (IDs unchanged). The collector session in Herdr
  (unifiedcollector space) applied the shared grammar and pushed it as
  `7a1edd73`; its hourly status stays in Digests (muted periodic digest,
  Operations is for interactive traffic - decision accepted), unthreaded
  notices now default to Operations (404119), and the 15-min delta threads
  to Digests explicitly. `DASHBOARD_URL` stays localhost because the
  collector dashboard has auth disabled and must not bind a public
  interface. Its compose hash guard was audited and re-frozen.

## Review queue hardening (2026-12-18)

- Merge-card callback tokens are stateless (32 UUID bytes, base64url, 43
  chars) so buttons keep working across scheduler restarts; the in-memory
  store remains only for legacy/non-UUID tokens.
- Scheduler auto-merges cross-platform pairs that carry a VERIFIED identifier
  signal (WhatsApp phone, email, commit email, photo...), score >= 95 and
  non-contradicting names. Merges go through the same service the dashboard
  button uses (`src/pipeline/entity_merge.py`): links/signals moved, merge log,
  hash-chained audit and a calibration label. Toggle with
  `ANALYZER_AUTO_MERGE_VERIFIED=0`; family-shared phones stay separate because
  disjoint names block the merge.

## Next
1. Timeout bump + office/OCR sanitize committed and pushed to main
   2026-12-16 (Bryan direction); confirm CI (coverage gate pre-existing red).
2. Watch next runs: group graphs ok under 1200 (item 5), recon tick orphan
   trend (item 3), media_pdf_text stays clean (item 2).
3. After next full run: resize the four 3600-probe caps from measured
   durations (item 5). Bryan call remains: 100% coverage gate (52.45%
   pre-existing; fund DB seeding vs lower fail-under).
4. Bryan: spot-check 58 medium-confidence LLM adjudication labels (SPEC-02).
5. Instagram `tagged_in`: collector-owned (explicit tagger payload + backfill).

## Branch audit 2026-12-27
- Local main fast-forwarded to origin/main (`fcdd630`, 3 commits incl.
  heartbeat + .env.tpl Shared-vault refs). Only remote branch was
  dependabot PR #8 (source-map-js 1.2.1→1.2.2, package-lock only):
  merged `--no-ff` as `ea41383`, pushed, PR auto-closed MERGED, remote
  branch auto-deleted. No local non-main branches, stashes, extra
  worktrees, or uncommitted work existed. Final: main only, clean, 0/0.
- Frontend `npm ci` installs source-map-js 1.2.2; `npm run build` passes.
  Local host pytest (no-DB, 7 insightface-dependent modules ignored):
  5317 passed / 341 failed / 72 skipped — failures trace to missing
  `insightface` in the host env, not this JS-only merge (last docker
  full run in STATE above: 5742 passed / 2 failed).
