# Handoff: Kiro → Agy (2026-12-02)

## Session Reference
- **Kiro session**: Check `.agents/STATE.md` and `.agents/JOURNAL.md` for full history
- **Commits this session**:
  - `52aba41` — fix(contract,storage): re-derive collector contract and correct storage binds
  - `61d4424` — feat(ledger,docs): add 8 new sources with 50 tables to data-quality ledger
  - `ab0c334` — fix(ledger): correct freshness columns for bluesky and recon tables

## What Was Done

### Contract Step 2 — COMPLETE
1. **Live contract validation**: Ran `validate_live_collector_schema` against live collector DB (localhost:5500)
   - Result: PASSED
   - 199 tables in live collector
   - All 58 contract tables present
   - 141 unknown tables (collector-internal, expected)
   - No type/nullability mismatches

2. **Data-quality ledger expanded**:
   - Added 8 new sources: `strava`, `lemon8`, `youtube`, `pinterest`, `snapchat`, `airbnb`, `bluesky`, `recon`
   - Wired 50 new tables into freshness tracking
   - Total sources: 19 (was 11)
   - Fixed freshness columns for `bluesky_profiles` (uses `probed_at`) and `recon_observations` (uses `last_seen_at`)

3. **Contract doc updated** (`docs/collector-contract.md`):
   - Added sections for Pinterest, Snapchat, Airbnb, Bluesky
   - Added `telegram_poll_votes`, `telegram_join_leave_events`, `search_documents`
   - Updated table count from 45 to 58

4. **All tests pass**: 9 contract + 6 ledger = 15 passed

### Supabase — BLOCKED (org-level restriction)

**Finding**: The org `ogqkvsdelibnqerbzwcj` is on free plan and currently restricted. The unifiedanalyzer project DB is only ~30 MB (well under 500 MB limit), so the restriction is likely:
- Org-level quota exceeded (maybe from sgcertwatch or accumulated usage)
- Or egress/compute quota hit

**PAT**: Store in `~/.config/supabase/pat.txt` or pass via environment. Ask Bryan for the token.

**Resolution needed**:
1. Wait for quota reset (user says ~14 Dec)
2. Or upgrade org to paid plan
3. Then restore project via dashboard or API

**Supabase project details**:
- Project ref: `sfwmbqkvrogyytdxisvj`
- DB size: ~30 MB total (28 MB in `normalized_indicators`, rest in auth/storage schemas)
- Org: `ogqkvsdelibnqerbzwcj` (free plan)

### Phase 1 — HELD
Waiting for Bryan to confirm unifiedcollector is done before starting Phase 1 (track Collector service renames).

---

## What's Not Done / Next Steps

### Immediate (when Supabase access restored)
1. Run `SELECT pg_size_pretty(pg_database_size('postgres'));` to verify DB size
2. Prune `normalized_indicators` rows older than 7 days (Bryan's decision):
   ```sql
   DELETE FROM normalized_indicators 
   WHERE last_seen_at < NOW() - INTERVAL '7 days';
   ```
3. Test REST API and direct DB connection work
4. Resume 15-minute cron export

### Contract Step 2 remaining
- Run full test suite (only contract + ledger tests run so far, not full 5,535 tests)
- Test new ledger queries against live collector in production

### Phase 1
- **HELD** until Bryan confirms unifiedcollector is done
- See `.agents/handoffs/2026-10-14-unifiedanalyzer-final-plan.md` for full 10-phase plan

### Inherited backlog
- Restore drill/full backup proof
- Readiness degraded checks
- stream_alert_worker/face_worker triage

---

## Key Files to Read
- `.agents/STATE.md` — current task state
- `.agents/JOURNAL.md` — decision history
- `.agents/handoffs/2026-10-14-unifiedanalyzer-final-plan.md` — Bryan-approved 10-phase plan
- `docs/collector-contract.md` — contract specification (58 tables)
- `src/pipeline/collector_contract.py` — contract validator
- `src/pipeline/data_quality_ledger.py` — 19 sources wired

---

## Environment Notes
- Machine: L390 (Debian)
- Collector DB: `postgres://collector:collector@localhost:5500/unifiedcollector`
- Analyzer DB: `postgres://localhost:5434/unifiedanalyzer` (local container)
- Supabase PAT: Ask Bryan for token (read-only, org restricted)
