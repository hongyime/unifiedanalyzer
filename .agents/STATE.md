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

## 2026-12-16 leftovers triage (this batch)
1. **resolve_entities does NOT pass in full runs.** Current full run:
   `skipped/TimeoutError` after 1565s — cancelled at the Phase-5 pool acquire
   right after Phase 4.5 (155,599 username-less profiles, 44s). The 600s cap
   fired ~03:21Z but delivery waited for the next await because Phases 3-4.5
   are one long sync stretch (Phase 4 is O(n^2) fuzzy over singles). Last ok:
   2026-12-15 01:21 incremental (494s). Fix in this batch: registry timeout
   3600 for resolve_entities, Phase 4 via `asyncio.to_thread`, per-iteration
   `asyncio.sleep(0)` yields in Phase 3/4.5 loops. **Confirm PASS on the next
   full run after deploy+restart** — until then no Phase-5 persist has landed
   since the recon minting widening.
2. **media_pdf_text DataError FIXED.** Lone surrogates from pypdf crashed the
   Postgres encode (5 recurrences, same syllabus PDF, Dec 14-16). Sanitized
   at extraction (`utf-8/replace`) + regression test. Note: office/OCR text
   paths were not changed (no recurrence observed).
3. **Recon orphan re-measured 2026-12-16 (newest 1000 obs): 982 orphan**
   (scoped 847, platform_id hits 4, username hits 14, ambiguous 0). Baseline
   was 937/1000 backlog, 32 pid-hits/1000. Total scoped backlog:
   12,153/191,948 obs. Minting has NOT landed yet (blocked by item 1 — no
   completed Phase-5 persist since widening), so re-measure again after the
   first full resolve completes post-fix.
4. **CI verdict pending this PR.** `ci.yml` (100% coverage + test-db) runs
   only on pull_request — direct-to-main batches never triggered it. Last CI
   runs (2026-09-27 PRs) failed at the Run-tests step; logs expired. This
   batch goes through a PR so CI finally reports.
5. **Dec-15 22:18 wedge identified:** last ok phase `whatsapp_group_graph`
   22:57:27Z, heartbeat silent from 22:58:50Z, stale-cleaned 00:30Z (90-min
   env threshold) — wedge phase = `telegram_group_graph` (next), sync block
   with no heartbeat. Current run passed whatsapp ok (574s, 04:10Z) with
   heartbeat fresh into telegram_group_graph at last check — watch its row.
6. **Housekeeping:** STATE.md pruned (this file) + archived; `last_sync.txt`
   is an auto-updated timestamp left unstaged (pre-existing).

## Next
1. Deploy this batch (restart scheduler+analyzer only when no run active, or
   supersede like prior batches); confirm resolve_entities **ok** on next
   full run, then re-measure recon orphan rate (item 3).
2. Watch `telegram_group_graph` row on current/next runs (item 5) and
   media_pdf_text clean on next run (item 2).
3. Bryan: spot-check 58 medium-confidence LLM adjudication labels (SPEC-02).
4. Instagram `tagged_in`: collector-owned (explicit tagger payload + backfill).
