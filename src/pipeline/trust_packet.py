"""SPEC-14: replayable trust packet (core builder; CLI + scheduler use it).

Packet = canonical-JSON payload (DB counts, gold corpus hashes, latest
backup archive hash when present, SLO rollup state) + packet_sha256 over
the payload. verify_packet recomputes the hash — tampering fails closed.
Backups are optional: with no dumps on disk, backup is null (the packet
still attests counts/gold/SLO state).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_packet(payload: dict) -> dict:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    packet = dict(payload)
    packet["packet_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    return packet


def verify_packet(packet: dict) -> bool:
    claimed = packet.get("packet_sha256")
    if not claimed:
        return False
    payload = {k: v for k, v in packet.items() if k != "packet_sha256"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest() == claimed


async def gather_counts(conn) -> dict:
    counts = {}
    for name, table in (
        ("entities", "entities"),
        ("timeline_events", "timeline_events"),
        ("identity_signals", "identity_signals"),
        ("merge_decisions", "merge_decisions"),
        ("media_stage_runs", "media_stage_runs"),
        ("enrichment_jobs", "enrichment_jobs"),
        ("source_run_status", "source_run_status"),
    ):
        counts[name] = int(await conn.fetchval(f"SELECT count(*) FROM {table}") or 0)
    label_rows = await conn.fetch(
        "SELECT source, count(*) AS n FROM identity_labels GROUP BY source"
    )
    slo = await conn.fetchrow(
        "SELECT count(*) AS rows, max(day)::text AS latest_day FROM slo_daily"
    )
    return {
        "counts": counts,
        "labels_by_source": {r["source"]: int(r["n"]) for r in label_rows},
        "slo_daily_rows": int(slo["rows"] or 0),
        "slo_latest_day": slo["latest_day"],
    }


def latest_backup(backup_dir: Path) -> dict | None:
    if not backup_dir.exists():
        return None
    dumps = sorted(backup_dir.rglob("*.dump"), key=lambda p: p.stat().st_mtime)
    if not dumps:
        return None
    latest = dumps[-1]
    return {
        "file": latest.name,
        "bytes": latest.stat().st_size,
        "sha256": _sha256_file(latest),
    }


def gold_hashes(gold_dir: Path) -> dict:
    gold = {}
    if gold_dir.exists():
        for f in sorted(gold_dir.glob("*.jsonl")):
            gold[f.name] = {"sha256": _sha256_file(f), "rows": sum(1 for _ in f.open())}
    return gold


async def write_trust_packet(conn, *, gold_dir: Path, backup_dir: Path, out_path: Path) -> dict:
    payload = {
        "kind": "unifiedanalyzer-trust-packet",
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **await gather_counts(conn),
        "gold": gold_hashes(gold_dir),
        "backup": latest_backup(backup_dir),
    }
    packet = build_packet(payload)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(packet, indent=2, sort_keys=True) + "\n")
    return packet
