# Supabase diagnosis — unifiedanalyzer (step 1, read-only)
Repo: /home/bryan/Projects/unifiedanalyzer
Supabase project: sfwmbqkvrogyytdxisvj, org ogqkvsdelibnqerbzwcj (same org as sgcertwatch, which is 402-restricted until 14 Dec 2026 — do NOT assume this project is restricted; check live state).
Context: Bryan asked for every repo's Supabase usage to be checked against the free tier ($0, no Pro) and optimized to fit under it. theprawnhunter and sgcertwatch were already diagnosed; this repo was untouched.

Do ONLY step 1:
1. Find every Supabase usage in this repo: tables, queries, realtime, storage, edge functions, cron/ingest jobs. Check repo .env / config for the Supabase URL + keys — use ONLY credentials already present in this repo on this machine. Do NOT ask for credentials, do NOT fetch them from anywhere else, do NOT paste any secret value into your report or chat.
2. If live DB access works, get live table sizes + row counts and the project's current usage pressure (DB size vs 500 MB free tier, log ingestion, egress drivers). If live access does NOT work, say so plainly and do the analysis from code only.
3. Rank the optimization levers (retention, indexes, polling/cadence, query rewrites, batching, caching) with the estimated saving for each, best-effort numbers only — never invent a number; mark estimates as estimates.
4. Write the full report to /home/bryan/Projects/unifiedanalyzer/supabase-diag-2026-11-29.md (findings, numbers with source, ranked fixes, what needs a decision).
Rules: read-only. No code changes, no DB writes, no deletes, no pausing anything, no commits. When the report is written, stop and reply DONE.
