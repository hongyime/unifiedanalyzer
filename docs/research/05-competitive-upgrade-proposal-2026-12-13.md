# UnifiedAnalyzer competitive-upgrade proposal — 2026-12-13

Research + proposal only. No application code was edited for this document.
Raw Cairn harvest (record, not this proposal): E14
`C:\Users\bryan\Projects\theprawnresearch\docs\research\04-unifiedanalyzer-cairn-harvest-2026-12-13.md`
(home copy: `docs/research/04-unifiedanalyzer-cairn-harvest-2026-12-13.md`).
Cairn project: `proj_004` on E14 (`prawn-e14`, API `http://localhost:8000`),
created 2026-12-13T13:22:32Z, completed 2026-12-13T22:39:08 E14-local per timeline.
Facts merged here: f001=B, f002=D+10x, f003=C+D, f004=C, f005=B#4, f006=A.
C/D items duplicated across f003/f004 and f002/f003 are merged below, not
double-counted. Bootstrap intent i001 never concluded (worker claim
oscillation for ~35 min); category intents i002–i005 were declared directly
and concluded by `codex_oauth` workers after a simplification hint (h004:
top 2–3 per category, grouped coverage — not a block per named feature).

## Verification performed before any of this was trusted (Phase 1C)

- Every repo file path cited by Cairn was checked on this machine: **43/43 exist**
  (incl. `src/face/api/auth.py`, `src/face/discovery/manager.py`, `src/eval/*`).
- Every dated URL in the harvest was re-opened locally 2026-12-13: **69/69 HTTP 200**.
- Load-bearing external claims checked via GitHub API / raw files 2026-12-13:
  Splink MIT 2,633★; dedupe MIT 4,535★; RapidFuzz MIT 4,246★; Zingg AGPL-3.0
  1,284★; recordlinkage BSD-3 1,066★ (last push 2024-02-21); Holehe GPL-3.0
  15,995★ (last push 2024-09-10); Sherlock MIT 122,709★; **WhatsMyName
  archived=true, pushed 2026-11-09**; **fastText archived=true, pushed
  2024-03-22**; FAISS MIT 42,108★, latest release v1.16.1 (2026-12-04);
  HDBSCAN BSD-3 3,166★; Immich AGPL-3.0 121,342★; Sentence Transformers
  Apache-2.0 19,374★; spaCy MIT 34,141★; DuckDB MIT 43,962★; pgvector
  META.json v1.0.0 / PostgreSQL license / PG15+; **InsightFace: code+SDK MIT,
  open model packages "non-commercial academic research only"** (raw
  `server/LICENSING.md`); pgBackRest MIT, **latest release/2.60.1
  (2026-11-16)** — f002's "v2.59.2" is stale and discarded; Hypothesis MPL-2.0;
  prometheus_client Apache-2.0 (SPDX via API; f002's "AND BSD-2" not checked);
  multilingual-e5-small license=mit (HF API); Ollama repo MIT 190,080★.
- **Discarded / not reused:** LibrePhotos "2.25 GiB ML scan" figure (unverified);
  DuckDB PDF p.1872 spill/OOM detail (unverified); PhotoPrism claim sourced only
  to opensaurus.org (third-party aggregator — dropped); WMN site count: Cairn
  says 691 upstream, this repo's vendored `data/wmn-data.json` has **716** sites —
  both noted, neither used as a target metric. Ollama "398 MB" model-size grep
  did not surface on the live page — not reused.
- Local-only corrections to Cairn claims: `src/face/engine/detector.py` and
  `gan_detector.py` ARE live (imported by `src/face_worker.py`,
  `src/pipeline/gan_face_screening.py`); the dead set is
  `src/face/discovery/*` (2,037 lines) + `src/face/main.py` (318) +
  DeepSORT parts of `src/face/pipeline/processor.py`, reachable only via
  `src/face/main.py` and 5 test files (verified by grep; no compose/Dockerfile
  entrypoint references them).

---

## 1. Baseline

**System.** Local-first personal OSINT analysis engine (Python, FastAPI,
Postgres 16 + pgvector, React 19/Vite dashboard). Reads the sibling
`unifiedcollector` firehose and resolves cross-platform accounts into unified
`entities`, builds a unified timeline, profiles behavior/location, indexes
faces, raises alerts. 192 `src/**/*.py` files, 58,101 LOC in `src/`
(pipeline 30,781); 265 test files; 92 API routes in 23 route modules; 17
React pages. Three prod processes (`analyzer` API :8002, `scheduler`,
`face_worker`) + `stream_alerts` worker, one solo maintainer, $0 budget.

**Machines.** Prod host (per README/STATE): Windows box with SMB drives
W:/X:/Y:/Z:, derived artifacts on Z:, collector media read-only. This
snapshot's dev clone: `prawn-3410`, 31 GiB RAM, 8 cores (i5-10210U), 444 G
disk 63% used, 11 GiB swap used at snapshot. E14 research host: 15.8 GiB,
same CPU class. **Prod compose caps are the binding constraint:**
postgres 2g, analyzer 512m, scheduler `${ANALYZER_SCHED_MEM:-1536m}`/2 cpu,
face_worker 768m/2 cpu (nice 10), stream_alerts 128m
(`docker/docker-compose.yml`).

**Scheduler shape.** Incremental ~60 min (`INCREMENTAL_RUN_INTERVAL_MINUTES`),
full_resolution ~12h (`FULL_RESOLUTION_INTERVAL_HOURS`), ~80 named phases in
resource classes (db/collector_db/cpu/vector/media_io/notification/geocode),
per-phase timeouts (default 600s; timeline 3600s override; per-source
`TIMELINE_SOURCE_BUDGET_SECONDS=300`), heartbeat + stale-lock clearing,
`run_phase_status` coverage rows, repeated-failure Telegram alert at 3×.
The incremental and full phase sequences are two hand-duplicated ~150-line
lists in `src/pipeline/incremental_runner.py` (1,223 lines).

**Top logged failures (STATE.md/JOURNAL.md, the only log evidence available
on this dev clone — the prod Windows host's live logs were not read):**

1. **OOM kills under the 1536m cap.** `topical_similarity` OOM-killed every
   full_resolution from 2026-12-03 until pgvector `avg()` centroid fix
   (`6c1766a`, first completed full_resolution since 2026-09-29 on 12-06).
   2026-12-06..08: 9 runs died, mostly `content_fingerprint` +
   `contact_extraction` loading all 2.3M Telegram messages into Python;
   bounded fixes 2026-12-09 (`8944065` linked-ids-only SQL ANY + newest-500;
   `07adebd` server cursor; dry runs 217 MB / 64 MB). Post-fix clean-run
   confirmation is still an open STATE "Next" item.
2. **Silent starvation.** 600s phase cap cancelled timeline builds inside
   Telegram every run → whatsapp/tiktok/youtube/lemon8/threads/facebook/
   website/x had no new events since late Sept 2026. Fixed with
   `DESC NULLS LAST` index scan, per-source budgets, 3600s timeline override
   (`dcaf3da`; verified ~6 min all-source incremental 2026-12-06 02:12).
3. **Quiet/partial sources:** recon random-UUID cursor (→ keyset, 9,005
   signals, 0 dup ids); Facebook Pages leaking as people (91 entities /
   1,916 signals reversed, `475d6d8`); media batches starved all but
   website/search until round-robin fairness (`cc4a1b7`,
   `MEDIA_FAIR_WINDOW_DAYS=7`); lexical_nlp looping on 2 orphan embeddings.
4. **Face safety:** drive kNN crossed-refs created 3 cluster collisions → 0
   after unsafe-link purge re-applied (`d5e15af`, 2026-12-06).
5. **External reds (not code defects):** WhatsApp QR unpaired; Supabase
   PostgREST 402 `exceed_db_size_quota` org-level on the $0 tier until the
   ~2026-12-14 reset, 7-day retention (32,266 indicator rows pruned 12-03).
6. **Docs/packaging rot (verified locally):** README links 4 docs that do
   not exist (`docs/analyzer_overview.md`, `media_analysis_plan.md`,
   `storage_drive_plan.md`, `facetracker_merge_plan.md`; only
   `docs/collector-contract.md` remains); `pyproject.toml` is an empty
   root-owned **directory** — there is no valid packaging metadata, while CI
   still enforces `--cov-fail-under=100` (`.github/workflows/ci.yml:162`).

**Test & eval surface.** Full suite 2026-12-09 in a disposable container:
**5,566 passed, 59 skipped, 0 failed** (STATE.md). CI `Build Check`
python-test job needs two disposable DBs (`analyzer_ci`/`collector_ci`) and a
pinned collector checkout (`2f06425`, draft Collector PR #31) and a **100%
coverage gate**; on `main` pushes the green workflows observed 2026-12-13 are
the security/publish ones (CodeQL, Semgrep, Bandit, TruffleHog, LFS Guard,
Publish container images) — the full python-test job is PR-triggered.
Eval harness exists (`src/eval/metrics.py`, `runner.py`) but seed sets are
smoke-scale (100-case sentiment factory, 40 search queries in
`src/eval/seed_sets.json`); no adjudicated identity gold-pair corpus exists.
Test-file counts by area (proxy for coverage, NOT pass rates): entity 13,
api_routes 7, graph 7, timeline 9, face 9, media 8, db 8, recon 6, identity 5,
alert 4, telegram 3, facebook 3, eval 3, health 3, supabase 3, strava 2,
contact 2, content_fingerprint 2, readiness 2, ledger 2, dashboard 2,
topical 1, bluesky 1, airbnb 1, instagram 1, lexical 0 (by name).

### Phase 0 feature table (checklist for everything below)

Uptime math: no time-weighted sampler exists anywhere in this system →
"unknown - Needs Seam" unless a STATE/CI window with N is cited. Success
rate math: passing/(passing+failing) from the last full-suite run
(2026-12-09: 5,566/(5,566+0) = 100% of non-skipped; 59 skipped excluded).
Per-feature rates are **not instrumented** — test-file counts are coverage
proxies only and are labelled as such.

| Category | Feature | Evidence (file paths) | Uptime | Success rate |
|---|---|---|---|---|
| A Identity | Entity resolution (fuzzy + shared contact) | `src/pipeline/entity_resolver.py` (1361L), 13 entity test files | unknown - Needs Seam | not instrumented - Needs Seam (suite 100% 2026-12-09) |
| A Identity | Deterministic merges (exact-handle, IG→Threads) | `deterministic_merge.py`, `threads_from_ig.py`; commits `d4b22fe`, `1b4c3f0` | unknown - Needs Seam | not instrumented - Needs Seam |
| A Identity | Signal fusion + calibration | `identity_scorer.py` (noisy-OR), `identity_calibration.py` (~200 labels needed) | unknown - Needs Seam | not instrumented - Needs Seam |
| A Identity | Per-source resolvers | `beeper_bridge.py`, `ig_geo_resolver.py`, `facebook_author_resolver.py`+`facebook_pages.py`, `strava_athlete_resolver.py`, `bluesky_identity.py`, `airbnb_ingest.py` | unknown - Needs Seam | not instrumented - Needs Seam |
| A Identity | Contact/bio extraction | `contact_extraction.py`, `bio_mention.py`, `content_fingerprint.py` (OOM history §1) | unknown - Needs Seam | not instrumented - Needs Seam |
| A Identity | Enrichment fanouts (holehe/sherlock/WMN/recon) | `email_recognition.py`, `recon_bridge.py`, `handle_fanout.py`, `wmn_fanout.py` (WMN gated OFF) | unknown - Needs Seam | not instrumented - Needs Seam |
| B Timeline | Unified timeline builder | `src/pipeline/timeline_builder.py` (1204L), 373 partitions, per-source budgets | Counts only: 2026-12-06..08 window 10 completed runs / 9 OOM-killed pre-fix (STATE.md) — not time-weighted uptime | not instrumented - Needs Seam |
| B Timeline | Interactions / proximity / conversation | `interaction_graph.py`, `account_proximity.py`, `conversation_analytics.py`, `temporal_correlation.py` | unknown - Needs Seam | not instrumented - Needs Seam |
| B Timeline | Behavior / location / Strava / Telegram-loc | `behavioral_profiler.py`, `location_evidence.py`, `location_inference.py`, `strava_segments.py`, `route_similarity.py`, `telegram_locations.py` | unknown - Needs Seam | not instrumented - Needs Seam |
| B Semantics | Lexical + topical similarity | `timeline_text_features.py` (lexical_nlp), `topical_similarity.py` (pgvector centroids, OOM-fixed) | unknown - Needs Seam | not instrumented - Needs Seam; topical 1 test file, lexical 0 by name |
| B Semantics | Embeddings / language / translation / sentiment | `timeline_embedder.py`, `text_embedder.py` (e5-small ONNX), `language_id.py`, `sentiment_emotion.py`; translation opt-in/off | unknown - Needs Seam | not instrumented - Needs Seam |
| B Semantics | Graph NL query (Ollama 0.5b) | `graph_nl_query.py`, `/nl-summary` (240s timeout, dossier fallback, never writes DB) | unknown - Needs Seam | not instrumented - Needs Seam |
| C Media | EXIF/OCR/pHash/PDF/office/video extraction | `media_analysis.py` (1017L), `media_analysis_tier1.py`, `media_common.py`; commit `a2dc449` exFAT wave sizing | unknown - Needs Seam | not instrumented - Needs Seam |
| C Media | Face worker (InsightFace+FAISS, 768m) | `src/face_worker.py`, `src/face/engine/detector.py`, `src/face/storage/*` | unknown - Needs Seam | not instrumented - Needs Seam |
| C Media | Face clustering / xref / GAN screening | `face_clustering.py` (1470L), `face_bridge_audit.py`, `gan_face_screening.py`; collisions 3→0 on 2026-12-06 | unknown - Needs Seam | not instrumented - Needs Seam |
| C Media | Dead vendored face discovery/DeepSORT | `src/face/discovery/*` (2037L), `src/face/main.py` (318L), `src/face/pipeline/processor.py` (606L) — compose-unreachable (grep-verified) | n/a (dead) | kept alive only by 5 pure-import test files |
| D Platform | Scheduler / incremental+full phases | `src/scheduler/scheduler.py`, `src/pipeline/incremental_runner.py` (1223L, duplicated phase lists) | see B Timeline row | not instrumented - Needs Seam |
| D Platform | API + dashboard + graph | `src/api/routes/*` (92 routes), `frontend/src/pages/*` (17), sigma/graphology `/graph` | unknown - Needs Seam | not instrumented - Needs Seam |
| D Platform | Alerts + Telegram merge bot | `alert_engine.py`, `stream_alerts.py` (128m, 30s poll), `src/notifications/merge_bot*.py` | unknown - Needs Seam | not instrumented - Needs Seam |
| D Platform | Readiness / health / data-quality ledger | `src/api/routes/readiness.py`, `health.py`, `data_quality_ledger.py` (10s/source timeouts), `collector_contract.py` (56 tables) | unknown - Needs Seam | not instrumented - Needs Seam |
| D Platform | Supabase compact export | `indicator_export.py` (direct-DB, no raw mirror); 402 quota red until ~2026-12-14 | unknown - Needs Seam (external quota) | not instrumented - Needs Seam |
| D Platform | Backup / recovery drill / eval | `src/db/backup.py`, `recovery_drill.py`, `src/eval/*` (smoke seeds only); full restore RAM-gated historically (200MB schema-only proof) | unknown - Needs Seam | not instrumented - Needs Seam |

**Blind spots.** (1) No per-feature uptime or success-rate instrument exists
— B1/D2 below build the minimal seam. (2) Prod-host live logs/DB were not
read (dev clone only); every prod claim above traces to STATE.md/JOURNAL.md.
(3) Identity precision is unmeasured: no gold pairs, calibration optional.
(4) Face model licensing: code is MIT but shipped weights' terms were never
gated in-repo (see C2). (5) `pyproject.toml` being a directory means
`pip install .`/build metadata paths silently don't exist.

---

## 2. Per-category upgrades

### Category A — Identity resolution + signal fusion (Cairn f006)

| Tag | Improvement | Evidence | Baseline→Target | Cost/API | Machine fit | Effort/Testability |
|---|---|---|---|---|---|---|
| Fix/Log | Immutable reversible merge-decision ledger; Meta-guaranteed IG/Threads kept separate from fuzzy inference; Pages/recon never auto-merge | `entity_resolver.py`, `deterministic_merge.py`, `threads_from_ig.py`, `identity_scorer.py`; STATE Pages incident (91 ent/1916 sig); Splink MIT 2,633★ concepts only (verified) | 100% merges carry score+rule version + ≥1 evidence ID; 0 Pages auto-merged; reversal replay identical; precision ≥0.98 / recall ≥0.90 on frozen 200-pair gold | $0 (Postgres/JSONL) | Narrow evidence rows fit 1536m; API paged reads 512m | Medium; seam exists (audit_log→decision JSONL outbox) |
| Competitive | Versioned source-aware blocking→scoring contract; noisy-OR stays baseline; calibrated model ships only if held-out precision +≥2pts at recall −≤1pt | dedupe MIT 4,535★, RapidFuzz MIT 4,246★ (verified) — benchmark comparators, not replacements; ~200 labels needed today | ≤100 blocked & ≤20 scored candidates/account; scorer p95 RSS ≤256MiB; +2pt gate else keep baseline | $0 offline | Blocking in SQL; training on 31GiB dev host only | Medium; needs gold set first (see Net-New N3) |
| Streamline | Budgets for bio/contact + recon/probe fanouts: dedupe targets, per-job time/RSS caps, persisted negative/cache outcomes, leads-only ≤0.5 until corroborated | Holehe GPL-3.0 15,995★; Sherlock MIT 122,709★; **WMN archived 2026-11-09** (verified); contact OOM history | ≤500 texts/account, ≤1000 rows/batch; subprocess ≤128MiB & ≤30s; 0 enrichment-only merges; 0 OOM in 30 full runs | $0 local; egress/ToS risk flagged | Serialized subprocess under 1536m; never in 512m API | Low–Med; fake-subprocess tests easy |

**A1 — Decision ledger.**
Human Eval: blind-review 100 accepted + 50 rejected merges from displayed
evidence only; pass ≥98% defensible and every sampled merge undoable.
Agent Eval: fixture (IG/Threads pair, handle collision, FB Page, DID/contact
conflict, merge→reverse sequence) passes iff membership+decision IDs match
golden snapshot on two consecutive runs.
Test Plan: new seam around `entity_resolver.py`/`deterministic_merge.py`/
`threads_from_ig.py`/`identity_scorer.py`; repro Page-as-person + equal-handle
cases; unit: signal normalization, reversal; integration: idempotent rerun,
rule-version migration, rollback. Edge: deleted source evidence.

**A2 — Calibrated contract.**
Human Eval: two reviewers label stratified 200 pairs; pass Cohen's κ ≥0.85
and threshold meets held-out precision target. Agent Eval: pinned labeled
fixture passes iff candidate caps never exceeded, outputs byte-stable under
pinned versions, conflicting high-score pair abstains.
Test Plan: baseline noisy-OR precision/recall first; tests around
`entity_resolver.py`, `identity_scorer.py`, `cross_source_signals.py`,
per-source resolvers. Edge: handle reuse, shared phone (two people), DID
conflict, sparse new account, missing-model fallback.

**A3 — Bounded enrichment queue.**
Human Eval: 50 queued records explainable (necessity, policy, wording,
negative≠absent); pass 100%, none stated as identity proof.
Agent Eval: fake subprocesses (hang, oversized stdout, exit≠0, rate-limit,
duplicate target, corroborated lead) pass iff one terminal class each,
limits enforced, cache suppresses dup, uncorroborated lead never merges.
Test Plan: job/result seam around `contact_extraction.py`,
`email_recognition.py`, `recon_bridge.py`, `phone_enrichment.py`,
`bio_mention.py`. Edge: Unicode emails, cursored 2.3M-shape fixture,
WMN-disabled path, malformed tool JSON.

> **Do Not Build (A):** do not replace the resolver with a heavyweight ER
> platform (Splink/Zingg are benchmarks, Zingg is AGPL/scale-oriented) or
> promote fanout hits into identity truth.

### Category B — Timeline / behavior / location + text semantics (f001, f005)

| Tag | Improvement | Evidence | Baseline→Target | Cost/API | Machine fit | Effort/Testability |
|---|---|---|---|---|---|---|
| Fix/Log | Per-source atomic run record (high-water cursor, counters, terminal reason, retry-after); one source's failure stops only that source; completion=f(source-runs) exported | Prior starvation+OOM (STATE); OTEL-python Apache-2.0 (verified) — borrow counter/histogram *shape* in local JSONL/DB, no collector | 30 runs: ≥99% eligible source-runs terminal; 0 cursor regressions; lag ≤2 intervals w/o external-blocked reason; p95 duration+RSS recorded ≥99% | $0 local rows | O(sources) bookkeeping; ≤256MiB/source child ceiling inside 1536m | Medium; **this is the uptime/success-rate seam** |
| Competitive | One bounded retrieval contract merging lexical_nlp+topical: SQL time/source filter → fixed-k → rerank → top-n links; exact-vs-ANN recall audit before any ANN | pgvector v1.0.0 META/PostgreSQL-license (verified; prod image is older 0.x — audit locally), Sentence Transformers Apache-2.0 19,374★ (verified); e5-small MIT (verified) | candidate_k ≤200, output_n ≤10 per job; recall@10 ≥0.95 vs exact on sample; semantic RSS ≤384MiB; 0 OOM/30 full runs | $0 (existing pgvector+ONNX) | Retrieval in 2g Postgres w/ `SET LOCAL` limits; no HNSW build under 1536m scheduler | Medium; merge two overlapping phases = also Streamline |
| Net-New | Evidence-carrying behavior/location aggregates: publish only with ≥2 supporting events, window, precision, provenance, contradiction state; raw events stay authoritative | DuckDB MIT 43,962★ + spaCy MIT 34,141★ (verified) as **dev/offline comparators only** (spill/RAM caveats unverified — dropped) | 100% assertions carry provenance; 0 single-low-precision-geocode assertions; ≥95% evidence-linkage on 100-case sample; ≤10k events & ≤256MiB/job | $0 (existing Postgres/fastText/VADER cache) | SQL chunks under 1536m; any DuckDB experiment dev-host-only | Medium; needs assertion/provenance schema seam |
| Streamline | graph_nl_query: allowlisted read-only query plan + evidence IDs, pinned model digest, 30s worker deadline (today 240s), dossier fallback on every failure | qwen2.5:0.5b page 200 (exact "398MB" unverified — dropped); e5 prefixes MIT (verified); **fastText archived 2024-03-22** (verified) | 100% accepted queries allowlisted+bounded w/ evidence IDs; 0 writes; p95 ≤30s; ≥95% correct-or-abstain on 100-query gold; timeout→dossier always | $0 local; abstention instead of hosted LLM | Inference serialized low-priority worker, never API path (512m) | Low; validator seam small, existing fallback already correct |

**B1 — Per-source SLO seam.**
Human Eval: review 30-run panel; pass iff every stale source shows
upstream-absence vs analyzer-failure distinction (100% of sample).
Agent Eval: fixture (1 slow, 1 OOM-sim, 2 healthy sources) passes iff healthy
cursors advance, exactly one terminal status/source-run, failed cursors stay
resumable, ineligible sources excluded from denominator.
Test Plan: repro delayed-Telegram starvation in `timeline_builder.py`/
`incremental_runner.py`; unit on run-record seam; integration: cursor
monotonicity, deadline expiry, RSS-kill classification, NULL ordering.
Edge: source empty vs source absent vs clock skew.

**B2 — Bounded retrieval.**
Human Eval: 50 multilingual time-filtered searches; pass ≥45/50 relevant in
top-10, every accepted link shows source/time/text evidence.
Agent Eval: fixed corpus passes iff k/n caps hold, ranked IDs deterministic
under pinned model/index, predicates satisfied, recall@10 ≥0.95 vs exact.
Test Plan: baseline vs current centroid path; integration around lexical +
topical; edge: empty/NULL embeddings, orphan rows (the b126e52 loop), selective
filter, cross-source duplicates, index-unavailable→exact fallback.

**B3 — Evidence aggregates.**
Human Eval: two reviewers, 100 assertions, evidence-only; pass ≥95%
supported, 0 provenance-less high-impact, disagreement ≤10%.
Agent Eval: synthetic conflicts (city disagreement, TZ-boundary, deleted
event, single-source claim) pass iff unsupported suppressed/marked, IDs exact.
Test Plan: assertion/provenance schema seam; unit thresholds/downgrades;
property TZ ordering; integration `location_evidence.py`,
`behavioral_profiler.py`, `strava_segments.py`, `telegram_locations.py`.
Edge: NULL coords, reused place names, cross-midnight routes, redaction.

**B4 — Graph-NL validator.**
Human Eval: 100 multilingual questions scored correct/abstain-quality;
pass ≥95 correct-or-safe-abstain, every answer cites exact evidence.
Agent Eval: injection/unsupported-join/empty/ambiguity/timeout fixtures
pass iff rejected or abstained, zero DB mutation, timeout→dossier.
Test Plan: plan/evidence envelope seam + `graph_nl_query` unit/integration;
edge: malicious post text, low-confidence langid, translation disabled,
e5 `query:` prefix correctness, model unavailable.

> **Do Not Build (B):** no hosted vector DB, no always-on LLM timeline
> interpreter, no autonomous location-prediction graph.

### Category C — Media + face engine (f003-C, f004 merged)

| Tag | Improvement | Evidence | Baseline→Target | Cost/API | Machine fit | Effort/Testability |
|---|---|---|---|---|---|---|
| Fix/Log | Manifested, resumable media admission: per-artifact stage record (hash, bounds, tool, time, RSS, terminal reason), 7d fairness age visible, one heavy child at a time | exFAT sizing `a2dc449` + fairness `cc4a1b7` (STATE); tesseract Apache-2.0, ffmpeg LGPL/GPL mix (ffmpeg.org/legal, 200); Immich AGPL-3.0 121k★ bounded-batch pattern (verified) | 1,000-item corpus: 100% terminal manifests, 0 dup artifacts after restart, ≥99% sources fairness-age ≤7d, child p95 RSS ≤256MiB (f004) / ≤192MiB target (f003) — adopt 192MiB, tune by measurement | $0 local tools only | 1 child ≤192MiB under 1536m scheduler / 768m face cap | Medium; manifest seam first |
| Fix/Log | Versioned read-only FAISS snapshot (one owner, atomic publish/rollback, model+dim+checksum manifest) **and** wire face API auth (currently unwired) **and** gate model licenses fail-closed | `src/api/face_mount.py` TODO(F4)×3 (verified in-tree); FAISS MIT 42,108★ v1.16.1 (verified); **InsightFace models non-commercial-only** (raw LICENSING, verified) | p95 worker RSS ≤700MiB/10k lookups; 0 mixed-snapshot reads; rollback ≤2s; 100% unauth mutations rejected+audited; 0 enrollments under unapproved model manifest | $0 FAISS; weights may NOT be $0-for-this-use — license review is a release gate, no biometric SaaS fallback | One mmap/read-only index in 768m worker; no second vector DB | Medium; **highest safety/compliance value in this proposal** |
| Streamline | Cluster lifecycle (candidate→reviewed→rejected→retired), HDBSCAN offline-proposal-only, model-version-partitioned; **delete `src/face/discovery/*`+`src/face/main.py`+DeepSORT refs** (2,355+ lines) after replacing 5 pure-import tests with entrypoint contract tests | `face_clustering.py` 1470L; collisions 3→0 (`d5e15af`); HDBSCAN BSD-3 3,166★ (verified); Immich lower-merge-threshold guidance (URL 200) | 0 cross-person merges in 200-pair adversarial holdout; 100% members traceable to media_id+index_version; rejected clusters excluded from identity signals; ≥15% reachable-code cut (discovery+main alone = 2,355 lines) | $0 local | Cluster new/changed only, batch RSS ≤512–600MiB, defer above cap | Low (deletion+test swap) / Med (lifecycle) |

**C1 — Media manifests.**
Human Eval: 50 mixed artifacts across sources; pass iff provenance/stage/
outcome shown for all, no unexplained skip, retries intelligible.
Agent Eval: corpus replay ×2 with injected ffmpeg timeout + restart passes
iff exactly one final manifest/media_id, hashes unchanged clean-vs-resumed.
Test Plan: repro pre-`cc4a1b7` starvation + slow-write condition around
`media_analysis.py`/tier1/common; edge: corrupt/encrypted PDF, 0-frame video,
hung OCR child, renamed SMB file, mid-wave write-speed drop.

**C2 — FAISS snapshot + auth + license gate.**
Human Eval: security review attempts unauth lookup, cross-role delete,
stale-index read during publish, unapproved-model enrollment; pass iff each
denied (401/403) or served from declared snapshot, each audited.
Agent Eval: two readers during atomic A→B swap pass iff results exclusively
A or B (never mixed), unauth→401/403, bad manifest blocks before decode.
Test Plan: seam at `src/face/api/auth.py` (exists, unwired), `face_worker.py`,
`face_mount.py`; edge: corrupt index, interrupted publish, concurrent delete,
missing/expired model license, duplicate vector ID, OOM pre-commit.
**First sub-step before any build: inventory which InsightFace weight files
are actually deployed and their `MODEL.LICENSE` terms.**

**C3 — Cluster lifecycle + dead-code deletion.**
Human Eval: 30 clusters incl. twins/lookalikes/recycled names/deleted-drive
media; pass ≥29/30 correct approve/reject with provenance understood.
Agent Eval: seeded near-neighbors + delete/re-add path pass iff no boundary
crossing, deleted media yields no live xref, restore idempotent, only
reviewed links reach identity consumers.
Test Plan: replay 3-collision fixture in `face_clustering.py`; entrypoint
contract tests for `face_worker` loop/ingest/scan replacing batch12/27/28/42
discovery imports; then delete discovery/main/DeepSORT. Edge: singleton/
noise, threshold tie, model-version split, SMB unavailable.

> **Do Not Build (C):** no second photo-management platform (Immich AGPL is a
> pattern source, not a dependency), no GPU stack, no automatic face-identity graph.

### Category D — Platform core / API / dashboard / alerts / ops / eval (f002, f003-D merged)

| Tag | Improvement | Evidence | Baseline→Target | Cost/API | Machine fit | Effort/Testability |
|---|---|---|---|---|---|---|
| Streamline | One versioned phase registry (modes, deps, timeout, RAM class, contract I/O, idempotency key) generating both run plans + ledger + contract checks; fix missing docs + replace `pyproject.toml` directory with real metadata | ~150 duplicated lines (`incremental_runner.py`); 4 missing linked docs + dir-as-pyproject (verified locally); PyPA spec + FastAPI/Pydantic MIT (URLs 200) | 100% of ~80 phases from registry; validator rejects cycle/dup/unknown-table/no-timeout; plan diff = 0 over 30 runs; 0 dead README links; `python -m build` metadata OK | $0 stdlib+existing deps; **reject Temporal/Airflow** | O(phases) parse, negligible | Med (touches scheduler core) — highest drift-kill ROI |
| Fix/Log | One bounded reliability surface: readiness+ledger+alerts+merge-cards emit terminal outcome records (deadline-skips, freshness, dedupe keys); low-cardinality `/metrics` (phase/source/status only) | 55.6s readiness violation (JOURNAL 2026-08-25); prometheus_client Apache-2.0 v0.26.0 (verified); stream poll 30s/1000/128m | 30d: ≥99% readiness within global deadline; 100% skips reasoned; ≥99% checks terminal-rowed; 0 duplicate cards per (alert_key,state_version); stream p95 RSS ≤96MiB | $0 local DB/JSONL; Telegram convenience-only, no hosted paging | Fixed label set fits 128m/512m; no entity/account labels ever | Med; complements B1 (share the seam) |
| Competitive | Restore + API-contract as release gates: weekly bounded restore drill on dev host w/ manifest+checksums; Schemathesis only vs disposable API; grow eval seeds into versioned gold fixtures | pg_restore docs (200); Schemathesis MIT 3,892★ mutates → disposable-only (verified); **pgBackRest MIT latest 2.60.1** (verified) — defer until native drills show a gap | Every RC: schema-restore pass; weekly representative restore w/ ≥99.99% row/checksum reconciliation; 92/92 routes contract-smoked; each critical evaluator ≥100 labeled cases | $0 pg_dump/pg_restore+pytest; no hosted backup/testing SaaS | Restore on 31GiB dev host only; never beside 2g prod PG | Med; build on `recovery_drill.py` |
| 10x Bet | **Replayable trust packet per release/run** (see §3) | Supabase 402 quota docs (200) + own observed 402; pg_dump/pg_restore (200) | weekly packet SHA-256 manifest; monthly capped restore proof; ≥200 identity gold pairs; regressions block merge w/o baseline-update approval | $0 local artifacts | SQL-keyset chunked export; "restore deferred: RAM" is a valid recorded outcome | Med–High (spike first) |

**D1 — Phase registry.**
Human Eval: operator explains 20 sampled generated phases (mode/timeout/UI
name) without reading scheduler code; one edit changes one phase.
Agent Eval: fixture registry (cycle, dup ID, unknown table, mode-only phase)
passes iff first three rejected deterministically, last appears only in mode.
Test Plan: minimal `PhaseSpec` seam near `incremental_runner.py`; unit/
property graph+schema tests; integration both plan builders +
`collector_contract.py`. Edge: disabled phase, mode-omitted dependency,
timeout override, renamed table, failed-phase recovery.

**D2 — Reliability surface.**
Human Eval: 10 injected conditions diagnosed <5 min each from dashboard
(no raw-log search), exactly one notification each.
Agent Eval: fake-clock/DB/Telegram passes iff expired deadline blocks later
stages w/ recorded skips, repeat poll emits no 2nd card, recovery = exactly
one resolved transition, no high-cardinality labels.
Test Plan: alert-state transition seam; `readiness.py`,
`data_quality_ledger.py`, `stream_alerts.py`, merge-bot callbacks; edge:
deadline during retry, restart mid-callback, untrusted source-name cardinality.

**D3 — Restore/contract gates.**
Human Eval: operator restores a drill archive unaided; sampled labels
adjudicable; stated RTO/RPO match measured.
Agent Eval: fixture archive (schema+data+blob+redacted row+migration) passes
iff counts/checksums match, redacted stays absent, disposable-URL guard holds,
seeded Schemathesis replay identical.
Test Plan: manifest/gold seam in `recovery_drill.py`, `src/eval/`, route
tests; edge: insufficient RAM/disk preflight, interrupted restore cleanup,
migration mismatch, production-URL refusal.

**D4 — Trust packet** — see §3 (10x Bet) for eval/test schema.

> **Do Not Build (D):** no distributed workflow engine, hosted
> observability/eval platform, full Supabase mirror, backup appliance, or
> production API fuzzer.

---

## 3. Net-new categories + 10x bet

**N1 (Net-New, from B3) — Evidence-carrying assertion layer.**
Behavior/location claims become publishable only with ≥2 supporting events,
window, precision, provenance, contradiction state. Trade-off: some true
single-source facts stay unpublished (by design — they remain drill-down
visible as raw events). Spike first: provenance schema + 100-case adjudicated
sample on existing location/behavior outputs; build only if ≥95% linkage and
0 single-geocode assertions (B3 evals above are the gate).

**N2 (Net-New, from A3) — Negative-cache enrichment queue.**
Every probe result (hit/miss/error/rate-limited) persists as a terminal,
TTL-cached lead record; repeat targets never re-probe. This is new
*category* behavior (today: fire-and-signal), sized ≤128MiB subprocess,
≤30s, serialized. Spike: fake-subprocess suite (A3 Agent Eval) before wiring
any real fanout. Risk: cache staleness masking reappearances — TTL + manual
requeue in the queue UI mitigate.

**N3 (Net-New, from A2/D3) — Versioned gold-set eval corpus.**
≥200 adjudicated identity pairs (κ≥0.85) + ≥100 representative API/alert
cases, versioned like code, run in CI with precision/recall reporting via the
existing `src/eval` harness and `identity_calibration` export path. This is
the prerequisite that makes A1/A2 targets falsifiable at all; today identity
precision is simply unmeasured. Spike: label 200 pairs from existing
merge-candidate/review data (Telegram bot decisions + `decision_replay.py`
already produce labeled outcomes — reuse them before hand-labeling).

**10x Bet (from D4/f002) — Replayable trust packet.**
One compact, versioned, offline-verifiable artifact per release/run:
contract snapshot + quality/SLO results + decision-JSONL digest + eval-corpus
result + RAM-gated restore proof, SHA-256 manifest. It converts four
separate operational promises (dashboard truth, Supabase compact export,
backup, eval) into one auditable packet a reviewer can verify offline in
≤15 min (Human Eval: 5 packets, hashes reconstructed, deferred restores
understood). Agent Eval: altered row/export, broken migration, quota-402,
threshold change each fail deterministically naming the exact gate; export
contains zero raw media; restore gate refuses inadequate RAM *before*
invocation. Trade-offs: real ongoing cost is the monthly restore drill and
gold-set upkeep (solo-maintainer burden — hence spike-first: one packet for
one release, manual restore, then automate only what survives contact).
Explicitly rejected inside the bet: pgBackRest adoption (defer until native
drills show a retention/RPO gap), Supabase as evidence store (402-quota by
design), hosted anything.

---

## 4. Master ledger

**Do Now ($0, low effort, testable)**
1. C2a — InsightFace weight/license inventory (read `MODEL.LICENSE` files; block enrollment on unapproved) — *test: manifest fixture w/ bad license rejected pre-decode.*
2. C3-delete — remove `src/face/discovery/*` + `src/face/main.py` + DeepSORT refs, swap 5 pure-import tests for `face_worker` entrypoint contract tests — *test: entrypoint contract suite green, reachable lines −2,355.*
3. D1-docs/pyproject — restore or delink the 4 missing docs; replace `pyproject.toml/` directory with real `[project]` metadata — *test: 0 dead README links; `python -m build` succeeds.*
4. B4 — graph-NL allowlist validator + 30s worker deadline behind existing dossier fallback — *test: injection/timeout fixtures abstain, 0 DB writes.*

**Do Next**
5. D1 — phase registry generating incremental+full plans (kills the drift class behind the Sept starvation).
6. B1+D2 — one shared seam: per-source/phase terminal outcome records + low-cardinality `/metrics`; this *creates* the uptime & success-rate math Phase 0 currently lacks.
7. A1 — reversible merge-decision ledger on the existing audit/outbox seam.
8. C1 — manifested media admission (192MiB child ceiling, fairness age).
9. C2b — FAISS versioned snapshot owner + wire `src/face/api/auth.py`.
10. A3/N2 — bounded enrichment queue with negative caching.
11. B2 — merged lexical+topical retrieval contract with recall audit.

**Explore / 10x Bets**
12. D4 trust packet (spike: one manual packet for one release first).
13. N1 evidence-carrying behavior/location assertions (spike on 100-case sample).
14. N3 gold-set corpus (spike: mine `decision_replay`/bot decisions before hand-labeling).
15. A2 calibrated scorer — only through the +2pt held-out gate; Splink/dedupe as dev benchmarks only.

**Missing Eval Prerequisites (build these seams first; everything above
that cites a % depends on them)**
- Per-feature uptime/success-rate instrument (B1/D2) — today: unknown/Needs Seam everywhere in Phase 0.
- Identity gold pairs ≥200 with κ≥0.85 (N3) — today: ~200 *needed*, 0 adjudicated in repo.
- Cluster holdout fixture (200 adversarial pairs) incl. replay of the 3 historical collisions (C3).
- Retrieval gold corpus w/ known relevant IDs for recall@10 (B2); 100-query multilingual gold for graph-NL (B4).
- Restore preflight (RAM/disk) returning a recorded "deferred" outcome instead of an OOM gamble (D3/D4) — STATE Next #1/#2 (confirm post-12-09 OOM fixes live) is the immediate instance.

**Do Not Copy / Delete or Merge Instead**
- Delete: `src/face/discovery/*`, `src/face/main.py`, DeepSORT path, stale F4 TODOs in `face_mount.py` (Faces page exists), dead README doc links.
- Merge: incremental+full phase lists → registry (D1); lexical_nlp+topical_similarity → one retrieval contract (B2); readiness/ledger/alerts outcome reporting → one seam (D2+B1); duplicate Cairn C/D items already merged in §2.
- Do not copy: Immich/PhotoPrism as dependencies (AGPL, >768MiB workers); Zingg (AGPL, scale-oriented); hosted vector/OCR/face/observability/eval SaaS (metered + egress of OSINT data); Temporal/Airflow for a sequential one-host scheduler; pgBackRest before native drills justify it; any always-on multi-model serving tier under the stated caps.
- Keep WMN fanout OFF (upstream archived 2026-11-09; vendored data is a frozen 716-site snapshot — treat as historical leads only).

## 5. What was not checked

Prod Windows host live logs/DB/container health (dev clone only; prod claims
trace to `.agents/STATE.md`/JOURNAL). DuckDB spill mechanics, LibrePhotos
benchmark figure, PhotoPrism internals, Ollama model byte-size (unverified —
dropped). prometheus_client BSD-2 clause (SPDX says Apache-2.0; immaterial).
Cairn coverage is grouped (h004 simplification): no per-feature blocks for
e.g. whatsapp_group_graph, translation worker, reverse-image providers —
individually thin/Needs Seam, covered only via their category items.
Post-2026-12-09 live confirmation that the OOM fixes ended the kills is
still owed by STATE.md Next #1–2 and gates B1's 30-run targets.
