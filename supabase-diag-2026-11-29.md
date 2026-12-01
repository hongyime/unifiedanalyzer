# Supabase diagnosis — unifiedanalyzer

Date: 2026-11-29

Scope: step 1 only. This was a read-only inspection: no application files,
configuration, database rows, storage objects, jobs, or Supabase settings were
changed. No credential value is included here.

## Executive finding

The configured project (`sfwmbqkvrogyytdxisvj`) is currently restricted for
`exceed_db_size_quota`. This is live evidence for this project, not an
assumption based on `sgcertwatch`. The Supabase Storage endpoint returned the
restriction message on 2026-11-29: the project owner must upgrade or remove
spend caps to restore service. That route conflicts with the stated $0/free-tier
goal unless the owner instead first makes space under the free-tier limit.

Direct PostgreSQL access also failed before any query could run:
`EAUTHQUERY: authentication query failed: connection to database not available`.
The configured REST server credential was rejected as `Invalid API key`.
Consequently, current remote table sizes, remote row counts, index sizes,
database-byte total, Storage inventory, egress, and log-ingestion metrics are
**not available** and are not estimated below.

The repository's only Supabase payload is intentionally compact, but it could
not be proven to be the source of the quota breach. The remote project may have
tables or consumers outside this repository.

## Repository usage inventory

### Configuration and access path

`.env` contains non-empty project ID, URL, publishable/anon credentials,
service/secret credentials, database password, and direct database URL. Values
were used only for the read-only connection probes and are omitted here. The
configured export mode is `postgres_direct`; batch size is 100.

`src/pipeline/indicator_export.py` selects direct PostgreSQL whenever the
database URL is present (lines 287-311). There is no active REST/Data API write
path in this repository.

### Tables and queries

The only remote table defined by this repository is
`public.normalized_indicators` (`src/pipeline/indicator_export.py:24-46`). It
contains normalized domain, email, IPv4, phone, username, and full-name values,
small metadata, timestamps, confidence, and source families. It has:

- primary key `id`;
- unique key `(indicator_type, normalized_value)`;
- index `(indicator_type, last_seen_at DESC)`;
- RLS enabled, with `anon` and `authenticated` revoked.

The exporter runs `CREATE TABLE IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`,
RLS enablement, and revoke on its schema-ensure path, then batches direct
PostgreSQL UPSERTs keyed by `(indicator_type, normalized_value)`
(`src/pipeline/indicator_export.py:48-83, 403-488`). It exports compact
indicators only; it does not mirror raw Collector text or media.

The status endpoint performs a remote readback: table existence, exact count,
and maximum `exported_at` (`src/api/routes/export.py:24-59`). The optional
`supabase-reconcile --clean` command can delete remote orphan rows, but it is
manual-only and was not run (`src/main.py:162-167, 543-565`).

### Realtime, Storage, Edge Functions, and platform cron

No Supabase Realtime client, replication/publication configuration, Storage SDK
or object operation, Edge Function invocation/deployment, or Supabase platform
cron job is referenced in repository code or configuration. Remote inspection
of publications, buckets, functions, and `pg_cron` was blocked by the project
restriction. Therefore this is a code-inventory conclusion, not a live claim
that those project resources do not exist.

### Scheduled ingest/export paths

There are two writers for the same compact mirror:

1. The Analyzer scheduler exports while its identity/indicator stage runs.
   Its configured incremental interval is 120 minutes. Each export pass uses
   batches of 100 and defaults to at most 10 batches, or 1,000 rows per pass
   (`src/scheduler/scheduler.py:256-258, 266-320`; `.env`).
2. The host user's crontab runs `scripts/run_supabase_export.sh` every 15
   minutes. It invokes `supabase-export --limit 100 --write`, which also asks
   the exporter to ensure the remote schema even when there are zero pending
   rows (`scripts/run_supabase_export.sh:6-9`; `src/main.py:520-527`). That is
   at most 400 attempted row exports per hour from cron, plus four connection /
   schema-ensure attempts per hour while idle.

The local success marker is stale: `last_sync.txt` was last modified
2026-10-16 14:30:03 UTC. This is consistent with the current restriction, but
does not itself prove why the project exceeded quota.

## Current measurements and limits

| Metric | Value | Source / confidence |
| --- | ---: | --- |
| Free-tier database budget used by this repo's guard | 500 MB | Code configuration, not a live account reading (`src/pipeline/indicator_export.py:299-310`) |
| Remote database size | Unavailable | Direct SQL connection failed before a query |
| Remote `normalized_indicators` rows and relation/index sizes | Unavailable | Direct SQL and REST readback unavailable |
| Remote log ingestion / egress | Unavailable | No management usage API credential or project access was available |
| Project state | Restricted for `exceed_db_size_quota` | Live Storage API response, 2026-11-29 |
| Local Analyzer staging relation | 31 MiB | Read-only query to `unifiedanalyzer_postgres`, current at inspection |
| Local Analyzer staged indicators | 32,855 rows | Read-only query to `unifiedanalyzer_postgres` |
| Locally marked exported | 32,266 rows | 31,185 domains; 136 emails; 296 IPv4s; 649 phones |
| Locally exportable pending/retry | 0 rows | Read-only query to `unifiedanalyzer_postgres` |

The 31 MiB local relation and 32,266 locally exported rows are **not** remote
Supabase measurements. They show the known payload is bounded and deduplicated,
but do not establish how much remote database space it occupies. Historical
handover evidence recorded 32,261 remote rows on 2026-10-12; it is stale and is
not used as a current metric.

## Ranked optimization levers

1. **Identify and retain/delete the actual quota consumer — highest priority.**
   This project is already unavailable for quota breach. Once read access is
   restored, inventory every non-system relation with exact row, heap, TOAST,
   and index bytes before changing retention. This repository's known remote
   table is only a compact, deduplicated mirror; the achievable saving is
   **unknown** until that inventory exists. A retention rule for stale
   `normalized_indicators` can only be chosen after deciding the required
   history window. No cleanup was run.

2. **Use one exporter cadence, not two — medium operational/log savings.**
   The 15-minute cron and scheduler both write the same outbox. Consolidating
   after service recovery would remove up to **4 connection/schema-ensure
   attempts per idle hour** and up to **400 cron-selected rows/hour**; actual
   data/egress saving is unknown because there are currently zero local
   exportable pending/retry rows. Keep one bounded batch path; do not add a new
   polling mechanism.

3. **Measure before altering the remote secondary index — possible database
   saving, unquantified.** The repository has no remote query that filters by
   `indicator_type` and orders by `last_seen_at`, so
   `idx_normalized_indicators_type_last_seen` may not serve this repository.
   Other project consumers are unknown. First collect `pg_indexes_size` and
   index-use statistics after access is restored; do not drop a unique/primary
   index and do not drop this secondary index blindly.

4. **Preserve the existing batched deduplicated UPSERT design — no new saving
   estimated.** It already limits a single cron invocation to 100 rows and
   stores one row per normalized `(type, value)`. The scheduler already caps a
   pass at 10 batches. Replacing it with another client, cache, or queue would
   add complexity without evidence of a storage benefit.

5. **Cache dashboard status only if post-recovery traffic proves material —
   low-priority egress/query reduction, unquantified.** The status/readiness
   path counts the remote table. A short-lived cache could reduce repeated
   dashboard probes, but it cannot address the current database-size breach.

6. **No repository-attributable Storage, Edge Function, Realtime, or egress
   cleanup is identified.** Estimated saving from this repository in those
   categories: **0 known bytes/requests**. This is not a claim about other
   project consumers.

## Decisions required before a follow-up step

1. Confirm whether this Supabase project is dedicated to unifiedanalyzer or
   shared. The repository can account for only `normalized_indicators`; a
   project-wide inventory is required before assigning blame or deleting data.
2. Choose a free-tier-compatible way to regain project access. The live service
   says upgrade/remove spend caps; neither was done. If preserving the $0 goal,
   authorize a project-owner recovery route that permits a read-only usage
   inventory and then explicitly chooses what old data may be removed or
   archived.
3. Decide the retention period and whether the compact indicator mirror must be
   complete history or only currently relevant indicators. This determines
   whether stale rows can be safely pruned.
4. After access returns, choose the single authoritative exporter: scheduler or
   15-minute host cron. The report recommends retaining one existing bounded
   path, not building a third mechanism.
5. Rotate/reconfigure the rejected REST server credential through the approved
   secret-management path, after confirming it belongs to this project. No
   credential was changed during this diagnosis.

## Evidence and limitations

- Repository source and configuration were searched with `rg`; credential
  values were never printed or copied.
- Remote direct PostgreSQL probe used a `BEGIN READ ONLY` transaction and
  failed at authentication before any select. No remote DDL/DML was issued.
- REST and Storage probes were GET/read-only. REST returned `Invalid API key`;
  Storage returned the quota-restriction message.
- Local staging counts were queried in an explicit read-only transaction. They
  are included solely to bound this repository's known payload.
