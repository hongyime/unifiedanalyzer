# Step 1 brief — re-verify the collector contract against the live collector (READ-ONLY)

Approved plan (Bryan 2026-11-30, in chat): step 1 of the unifiedanalyzer recovery.
You are a fresh Codex session. Do ONLY this step. No code changes, no DB writes,
no container restarts, no edits to either repo except the report file named below.

## Source of truth
- Contract: `docs/collector-contract.md` in this repo (frozen 2026-10-14, collector HEAD
  c97391af, 45 tables with key columns, contract validator `src/pipeline/collector_contract.py`).
- Live collector repo: `/home/bryan/Projects/unifiedcollector`.

## Checks (all read-only)
1. Snapshot the moving target first: `git rev-parse HEAD` + `git status --short` in the
   collector repo, and record them. Four agents are editing the collector live; your
   result is a snapshot at that HEAD + dirty list.
2. Table inventory: all 45 contract tables vs the live collector DB
   (`unifiedcollector_postgres`, read-only queries only, user `collector`).
   Known already: 43/45 present; `instagram_dm` + `instagram_dm_thread` missing (both
   marked deprecated in the contract). Confirm they are truly gone vs renamed.
3. Column check: every key column the contract lists for each present table — exists,
   type matches, nullable matches. List mismatches per table. Do not estimate.
4. New since the freeze: tables/services added after c97391af (incl. split services
   collector_exposure, collector_lemon8, collector_search, collector_strava,
   browser_ingest). List them, note which the analyzer does not know about, and
   whether any replaces a contract table.
5. Row freshness: recent row counts + latest timestamps per contract table. Say which
   tables are still receiving rows and which exist but are dead.
6. Live validator: run `src/pipeline/collector_contract.py` against the live DB
   read-only (it currently runs on fixtures in CI only). Record pass/fail per check.
   If it needs a small read-only adapter to run live, REPORT that as a step-2 fix —
   do not write one.
7. Code references: grep this repo's `src/` for references to the missing/renamed
   tables and columns. Say whether the code fails gracefully (contract invariant 2)
   or would crash the scheduler/API.

## Rules
- READ-ONLY: no DDL/DML on either database, no container restarts, no `docker exec`
  writes, no edits to either repo's working tree except the report file.
- No credential values anywhere in the report (key names only, never values).
- Do not delete, pause, restart, or reconfigure anything. Do not touch the live
  collector agents' work.

## Report
Write `.agents/contract-reverify-2026-11-30.md` in this repo with:
- per-table verdicts (present/missing/renamed + column mismatches),
- new-table inventory, freshness numbers,
- code-reference hits for the missing tables,
- go/no-go for step 2 (prove a small re-derivation) + the fix list step 2 must carry.
End your turn with the single word DONE when the report file is written.
