"""SPEC-14 spike: replayable trust packet (offline-verifiable manifest).

Packet = canonical-JSON payload (DB counts, gold corpus hashes, latest
backup archive hash, SLO rollup state) + packet_sha256 over the payload.
verify_packet recomputes the hash — tampering any field fails closed.

Usage (inside scheduler/analyzer container, src bind-mounted):
    python3 build_trust_packet.py GOLD_DIR BACKUP_DIR OUT_JSON
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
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


async def _gather_counts() -> dict:
    from src.db.connection import get_analyzer_pool

    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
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


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__)
        return 2
    gold_dir, backup_dir, out_path = Path(argv[1]), Path(argv[2]), Path(argv[3])

    async def _gather() -> dict:
        from src.db.connection import close_pools, init_pools

        await init_pools(apply_schema_ddl=False)
        try:
            return await _gather_counts()
        finally:
            await close_pools()

    gathered = asyncio.run(_gather())
    gold = {}
    for f in sorted(gold_dir.glob("*.jsonl")):
        gold[f.name] = {
            "sha256": _sha256_file(f),
            "rows": sum(1 for _ in f.open()),
        }
    dumps = sorted(backup_dir.glob("*.dump"), key=lambda p: p.stat().st_mtime) if backup_dir.exists() else []
    backup = None
    if dumps:
        latest = dumps[-1]
        backup = {
            "file": latest.name,
            "bytes": latest.stat().st_size,
            "sha256": _sha256_file(latest),
        }
    payload = {
        "kind": "unifiedanalyzer-trust-packet",
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        **gathered,
        "gold": gold,
        "backup": backup,
    }
    packet = build_packet(payload)
    out_path.write_text(json.dumps(packet, indent=2, sort_keys=True) + "\n")
    print(f"trust packet -> {out_path} sha256={packet['packet_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
