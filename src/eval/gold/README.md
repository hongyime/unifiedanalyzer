# Identity gold/silver corpora (SPEC-16)

Mined 2026-12-13 from the pre-wipe `identity_labels` export by
`scripts/build_gold_candidates.py` (the 2026-12-13 analyzer reset wiped the
source DB; entity UUIDs below may not exist in the rebuilt DB — pairs are
preserved as feature+label rows with provenance).

| File | Pairs | Pos/Neg | Provenance | Use |
|---|---|---|---|---|
| `identity_human_v1.jsonl` | 92 | 53 / 39 | Human dashboard decisions (`dashboard_merge` / `dashboard_dismiss`) | Gold candidates. Single-rater (Bryan via dashboard) — κ not computable until a second reviewer adjudicates (SPEC-16 T2). |
| `identity_silver_auto_v1.jsonl` | 2,326 | 2,326 / 0 | `auto_positive_v1` auto-labeler | Silver only: calibration training positives. NEVER use as gate truth (all positive, auto-derived). |

Rules (SPEC-16): a pair with any human decision is gold, never silver;
corpus version is pinned in every gate report; baseline changes need
recorded approval. To extend: export fresh labels from the live DB
(`identity_calibration export` for unlabeled candidates; dashboard decisions
accumulate in `identity_labels`), re-run the miner, append as v2 — never
edit v1 rows in place.
