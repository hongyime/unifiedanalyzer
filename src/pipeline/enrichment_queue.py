"""SPEC-03/15: bounded enrichment probe queue.

One seam for external-tool probes (holehe, sherlock, ...): dedupe by
(kind, sha256(normalized target)) with TTL caching of terminal outcomes,
and every subprocess run bounded by wall-time, output bytes, and RSS.
Results are leads only — callers stage them for review, never auto-merge.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import signal
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

TTL_BY_OUTCOME: dict[str, timedelta] = {
    "hit": timedelta(days=30),
    "miss": timedelta(days=7),
    "error": timedelta(days=1),
    "timeout": timedelta(days=1),
    "rate_limited": timedelta(hours=1),
}

import re as _re

_RATE_RE = _re.compile(r"(?<![\d.])429(?![\d.])|too many requests|rate[-\s]?limit", _re.I)


def normalize_target(kind: str, raw: str) -> str:
    value = str(raw or "").strip()
    if "email" in kind or kind.startswith("holehe"):
        return value.lower()
    if "sherlock" in kind or "username" in kind or "handle" in kind:
        return value.lstrip("@").lower()
    return value


def target_hash(kind: str, normalized: str) -> str:
    return hashlib.sha256(f"{kind}:{normalized}".encode()).hexdigest()


def classify_probe(
    *,
    returncode,
    stdout: str,
    stderr: str,
    timed_out: bool = False,
    oversized: bool = False,
    rss_exceeded: bool = False,
) -> str:
    if timed_out:
        return "timeout"
    # [+] result/legend lines are content, not errors: holehe's legend
    # ("[+] Email used, [-] Email not used, [x] Rate limit") must not trip.
    plain_stdout = "\n".join(
        line for line in stdout.splitlines() if "[+]" not in line
    )
    text = f"{plain_stdout} {stderr}"
    if _RATE_RE.search(text):
        return "rate_limited"
    if oversized or rss_exceeded:
        return "error"
    if returncode is None or returncode != 0:
        return "error"
    return "hit" if stdout.strip() else "miss"


def expires_at_for(outcome: str, now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) + TTL_BY_OUTCOME.get(outcome, timedelta(days=1))


@dataclass
class ProbeResult:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool
    oversized: bool
    rss_exceeded: bool
    duration_ms: int
    peak_rss_mb: float
    outcome_class: str


async def _read_capped(stream, cap: int, state: dict) -> bytes:
    chunks: list[bytes] = []
    kept = 0
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        if kept >= cap:
            state["oversized"] = True
            continue
        allowance = cap - kept
        chunks.append(chunk[:allowance])
        kept += min(len(chunk), allowance)
        if len(chunk) > allowance:
            state["oversized"] = True
    return b"".join(chunks)


def _sample_rss_mb(pid: int) -> float | None:
    try:
        with open(f"/proc/{pid}/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except (FileNotFoundError, ProcessLookupError, ValueError, IndexError):
        return None
    return None


def _kill_group(proc) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


async def run_probe(
    argv: list[str],
    *,
    timeout_s: float = 30,
    max_output_bytes: int = 65536,
    rss_cap_mb: float = 128,
) -> ProbeResult:
    started = time.monotonic()
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except (FileNotFoundError, PermissionError, OSError) as e:
        return ProbeResult(
            returncode=None, stdout="", stderr=str(e), timed_out=False,
            oversized=False, rss_exceeded=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            peak_rss_mb=0.0, outcome_class="error",
        )

    out_state: dict = {"oversized": False}
    err_state: dict = {"oversized": False}
    out_task = asyncio.create_task(_read_capped(proc.stdout, max_output_bytes, out_state))
    err_task = asyncio.create_task(_read_capped(proc.stderr, max_output_bytes, err_state))
    peak_rss_mb = 0.0
    timed_out = False
    rss_exceeded = False

    while proc.returncode is None:
        elapsed = time.monotonic() - started
        if elapsed > timeout_s:
            timed_out = True
            _kill_group(proc)
            break
        if out_state["oversized"] or err_state["oversized"]:
            _kill_group(proc)
            break
        rss = _sample_rss_mb(proc.pid)
        if rss is not None:
            peak_rss_mb = max(peak_rss_mb, rss)
            if rss > rss_cap_mb:
                rss_exceeded = True
                _kill_group(proc)
                break
        await asyncio.sleep(0.05)

    await proc.wait()
    out_bytes, err_bytes = await asyncio.gather(out_task, err_task)
    stdout = out_bytes.decode(errors="replace")
    stderr = err_bytes.decode(errors="replace")
    oversized = bool(out_state["oversized"] or err_state["oversized"])
    # Final RSS sample may have been missed for short-lived children.
    outcome = classify_probe(
        returncode=proc.returncode, stdout=stdout, stderr=stderr,
        timed_out=timed_out, oversized=oversized, rss_exceeded=rss_exceeded,
    )
    return ProbeResult(
        returncode=proc.returncode, stdout=stdout, stderr=stderr,
        timed_out=timed_out, oversized=oversized, rss_exceeded=rss_exceeded,
        duration_ms=int((time.monotonic() - started) * 1000),
        peak_rss_mb=round(peak_rss_mb, 1), outcome_class=outcome,
    )


async def reap_stale_jobs(conn, *, older_than_seconds: int = 600) -> int:
    """Terminalize jobs stuck in 'running' (crashed worker) as timeouts."""
    result = await conn.execute(
        """
        UPDATE enrichment_jobs
        SET status = 'finished', outcome_class = 'timeout',
            detail = 'reaped: stuck running beyond threshold',
            finished_at = NOW(), expires_at = NOW() + interval '1 day'
        WHERE status = 'running'
          AND created_at < NOW() - ($1 || ' seconds')::interval
        """,
        str(int(older_than_seconds)),
    )
    try:
        return int(str(result).rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return 0


async def enqueue_and_run(
    conn,
    *,
    kind: str,
    target_raw: str,
    argv: list[str],
    entity_ref: str | None = None,
    timeout_s: float = 30,
    max_output_bytes: int = 65536,
    rss_cap_mb: float = 128,
    result_count: int | None = None,
    force: bool = False,
) -> dict:
    await reap_stale_jobs(conn)
    normalized = normalize_target(kind, target_raw)
    thash = target_hash(kind, normalized)
    if not force:
        cached = await conn.fetchrow(
            """
            SELECT id::text AS id, outcome_class, result_count
            FROM enrichment_jobs
            WHERE kind = $1 AND target_hash = $2 AND status = 'finished'
              AND expires_at > NOW()
            ORDER BY created_at DESC
            LIMIT 1
            """,
            kind,
            thash,
        )
        if cached is not None:
            return {
                "job_id": cached["id"], "cached": True,
                "outcome_class": cached["outcome_class"],
                "result_count": int(cached["result_count"] or 0),
                "stdout": "", "stderr": "", "returncode": None,
            }

    job_id = await conn.fetchval(
        """
        INSERT INTO enrichment_jobs (kind, target_hash, target_label, target_ref)
        VALUES ($1, $2, $3, $4)
        RETURNING id::text
        """,
        kind,
        thash,
        normalized[:255] or None,
        entity_ref,
    )
    result = await run_probe(
        argv, timeout_s=timeout_s, max_output_bytes=max_output_bytes, rss_cap_mb=rss_cap_mb,
    )
    outcome = result.outcome_class
    if (
        result_count is not None
        and result.returncode == 0
        and not result.timed_out
        and outcome in ("hit", "miss")
    ):
        outcome = "hit" if result_count > 0 else "miss"
    count = int(result_count or 0)
    await conn.execute(
        """
        UPDATE enrichment_jobs
        SET status = 'finished', outcome_class = $2, returncode = $3,
            duration_ms = $4, output_bytes = $5, output_truncated = $6,
            peak_rss_mb = $7, result_count = $8, detail = $9,
            finished_at = NOW(), expires_at = $10
        WHERE id = $1::uuid
        """,
        job_id,
        outcome,
        result.returncode,
        result.duration_ms,
        len(result.stdout.encode()),
        result.oversized,
        result.peak_rss_mb,
        count,
        (result.stderr or None) and result.stderr[:500],
        expires_at_for(outcome),
    )
    return {
        "job_id": job_id, "cached": False, "outcome_class": outcome,
        "stdout": result.stdout, "stderr": result.stderr,
        "returncode": result.returncode, "result_count": count,
        "duration_ms": result.duration_ms, "peak_rss_mb": result.peak_rss_mb,
        "oversized": result.oversized,
    }
