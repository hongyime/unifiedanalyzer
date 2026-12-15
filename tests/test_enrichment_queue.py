"""SPEC-03/15: bounded enrichment probe queue (fake subprocesses + DB cache)."""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timezone

import pytest

from src.pipeline.enrichment_queue import (
    classify_probe,
    enqueue_and_run,
    expires_at_for,
    normalize_target,
    run_probe,
    target_hash,
)

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)
PY = sys.executable


def _argv(code: str) -> list[str]:
    return [PY, "-c", code]


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_normalize_and_hash():
    assert normalize_target("holehe_email", "  Foo@Bar.COM ") == "foo@bar.com"
    assert normalize_target("sherlock_username", "@SomeUser") == "someuser"
    h1 = target_hash("holehe_email", "foo@bar.com")
    assert h1 == target_hash("holehe_email", "foo@bar.com")
    assert h1 != target_hash("sherlock_username", "foo@bar.com")
    assert len(h1) == 64


def test_classify_probe_matrix():
    assert classify_probe(returncode=0, stdout="x", stderr="", timed_out=True) == "timeout"
    assert classify_probe(returncode=1, stdout="", stderr="HTTP 429 Too Many Requests") == "rate_limited"
    assert classify_probe(returncode=0, stdout="x" * 10, stderr="", oversized=True) == "error"
    assert classify_probe(returncode=0, stdout="x", stderr="", rss_exceeded=True) == "error"
    assert classify_probe(returncode=3, stdout="x", stderr="boom") == "error"
    assert classify_probe(returncode=None, stdout="", stderr="missing") == "error"
    assert classify_probe(returncode=0, stdout="[+] example.com", stderr="") == "hit"
    # tqdm progress stderr contains "1429.83it/s" — bare substring "429" must
    # not be misread as HTTP 429 (prod holehe jobs were false rate_limited).
    assert classify_probe(
        returncode=0, stdout="[+] example.com",
        stderr=" 47%|████▉ | 57/121 [00:10<00:08, 1429.83it/s]",
    ) == "hit"
    assert classify_probe(returncode=0, stdout="  \n", stderr="") == "miss"


def test_expires_at_ordering():
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    hit = expires_at_for("hit", now)
    miss = expires_at_for("miss", now)
    err = expires_at_for("error", now)
    rate = expires_at_for("rate_limited", now)
    assert hit > miss > err > rate > now


# ---------------------------------------------------------------------------
# Bounded subprocess runner (fake tools)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_run_probe_hit_and_miss():
    hit = await run_probe(_argv("print('[+] example.com')"))
    assert hit.outcome_class == "hit" and "[+]" in hit.stdout
    miss = await run_probe(_argv("print('')"))
    assert miss.outcome_class == "miss"


@pytest.mark.asyncio
async def test_run_probe_error_and_rate_limited():
    err = await run_probe(_argv("raise SystemExit(3)"))
    assert err.outcome_class == "error" and err.returncode == 3
    rate = await run_probe(_argv("import sys; sys.stderr.write('429 Too Many Requests'); raise SystemExit(1)"))
    assert rate.outcome_class == "rate_limited"


@pytest.mark.asyncio
async def test_run_probe_timeout_kills_child():
    res = await run_probe(_argv("import time; time.sleep(30)"), timeout_s=1)
    assert res.outcome_class == "timeout"
    assert res.duration_ms < 5000


@pytest.mark.asyncio
async def test_run_probe_oversized_output_capped():
    res = await run_probe(_argv("print('x' * 200000)"), max_output_bytes=1024)
    assert res.oversized is True
    assert res.outcome_class == "error"
    assert len(res.stdout.encode()) <= 1024


@pytest.mark.asyncio
async def test_run_probe_rss_cap_kills_child():
    code = "b = bytearray(200 * 1024 * 1024); b[0] = 1; import time; time.sleep(3); print('done')"
    res = await run_probe(_argv(code), timeout_s=10, rss_cap_mb=64)
    assert res.rss_exceeded is True
    assert res.outcome_class == "error"
    assert res.duration_ms < 8000


@pytest.mark.asyncio
async def test_run_probe_missing_binary_is_error_not_exception():
    res = await run_probe(["/nonexistent/definitely-not-a-binary-xyz"])
    assert res.outcome_class == "error"
    assert res.returncode is None


# ---------------------------------------------------------------------------
# DB-backed cache semantics
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_enqueue_cache_force_and_expiry():
    import asyncpg

    try:
        conn = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await conn.fetchval("SELECT 1")
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    kind = "sherlock_username"
    target = f"u{uuid.uuid4().hex[:12]}"
    thash = target_hash(kind, normalize_target(kind, target))
    try:
        first = await enqueue_and_run(
            conn, kind=kind, target_raw=target,
            argv=_argv("print('[+] GitHub: https://github.com/x')"),
        )
        assert first["cached"] is False and first["outcome_class"] == "hit"

        # Second call must NOT execute the (failing) argv: served from cache.
        second = await enqueue_and_run(
            conn, kind=kind, target_raw=target,
            argv=_argv("raise SystemExit(99)"),
        )
        assert second["cached"] is True and second["outcome_class"] == "hit"

        # force=True re-runs despite the cache.
        forced = await enqueue_and_run(
            conn, kind=kind, target_raw=target,
            argv=_argv("print('')"),
            force=True,
        )
        assert forced["cached"] is False and forced["outcome_class"] == "miss"

        # Expired cache entries are re-probed.
        await conn.execute(
            "UPDATE enrichment_jobs SET expires_at = NOW() - interval '1 second' WHERE kind=$1 AND target_hash=$2",
            kind, thash,
        )
        third = await enqueue_and_run(
            conn, kind=kind, target_raw=target,
            argv=_argv("print('[+] GitHub: https://github.com/x')"),
        )
        assert third["cached"] is False and third["outcome_class"] == "hit"
    finally:
        await conn.execute(
            "DELETE FROM enrichment_jobs WHERE kind=$1 AND target_hash=$2", kind, thash
        )
        await conn.close()


@pytest.mark.asyncio
async def test_reaper_terminalizes_stuck_running_jobs():
    import asyncpg

    from src.pipeline.enrichment_queue import reap_stale_jobs

    try:
        conn = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await conn.fetchval("SELECT 1")
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    kind = "sherlock_username"
    stale_target = f"stale-{uuid.uuid4().hex[:10]}"
    fresh_target = f"fresh-{uuid.uuid4().hex[:10]}"
    stale_hash = target_hash(kind, normalize_target(kind, stale_target))
    try:
        stale_id = await conn.fetchval(
            """
            INSERT INTO enrichment_jobs (kind, target_hash, target_label, status, created_at)
            VALUES ($1, $2, $3, 'running', NOW() - interval '2 hours')
            RETURNING id::text
            """,
            kind, stale_hash, stale_target,
        )
        reaped = await reap_stale_jobs(conn, older_than_seconds=600)
        assert reaped >= 1
        row = await conn.fetchrow(
            "SELECT status, outcome_class FROM enrichment_jobs WHERE id=$1::uuid", stale_id
        )
        assert row["status"] == "finished" and row["outcome_class"] == "timeout"
        # Enqueue path also reaps (fresh stale row planted after manual reap).
        await conn.execute(
            "UPDATE enrichment_jobs SET status='running', outcome_class=NULL, finished_at=NULL, expires_at=NULL, created_at=NOW()-interval '2 hours' WHERE id=$1::uuid",
            stale_id,
        )
        await enqueue_and_run(
            conn, kind=kind, target_raw=fresh_target, argv=_argv("print('[+] ok')")
        )
        row2 = await conn.fetchrow(
            "SELECT status, outcome_class FROM enrichment_jobs WHERE id=$1::uuid", stale_id
        )
        assert row2["status"] == "finished" and row2["outcome_class"] == "timeout"
    finally:
        await conn.execute(
            "DELETE FROM enrichment_jobs WHERE target_hash IN ($1, $2)",
            stale_hash, target_hash(kind, normalize_target(kind, fresh_target)),
        )
        await conn.close()
