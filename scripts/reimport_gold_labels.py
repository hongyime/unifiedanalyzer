"""Re-import human gold identity labels (src/eval/gold) into identity_labels.

Post-wipe the DB only held auto-seeded labels; the 92 human dashboard
decisions survived only in the mined gold corpus. identity_labels has no
FK to entities (PK is the pair), so rows with predecessor-DB UUIDs insert
cleanly as calibration training data. Idempotent: existing (entity_a,
entity_b) rows win (ON CONFLICT DO NOTHING).

Usage (inside scheduler/analyzer container, src bind-mounted):
    python3 reimport_gold_labels.py /app/src/eval/gold/identity_human_v1.jsonl
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import datetime
from pathlib import Path


def _parse_ts(value):
    if not value:
        return None
    s = str(value).strip().replace("Z", "+00:00")
    s = re.sub(r"([+-]\d{2})$", r"\g<1>:00", s)  # '+00' -> '+00:00' for fromisoformat
    return datetime.fromisoformat(s)


async def _run(gold_path: Path) -> dict:
    from src.db.connection import close_pools, get_analyzer_pool, init_pools

    rows = [json.loads(line) for line in gold_path.read_text().splitlines() if line.strip()]
    inserted = 0
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        for row in rows:
            result = await conn.execute(
                """
                INSERT INTO identity_labels (entity_a, entity_b, features, label, source, created_at)
                VALUES ($1::uuid, $2::uuid, $3::jsonb, $4, $5, $6::timestamptz)
                ON CONFLICT (entity_a, entity_b) DO NOTHING
                """,
                row["entity_a"],
                row["entity_b"],
                json.dumps(row.get("features") or {}),
                int(row["label"]),
                row.get("source"),
                _parse_ts(row.get("created_at")),
            )
            # asyncpg execute returns "INSERT 0 1" / "INSERT 0 0"
            if result.rsplit(" ", 1)[-1] == "1":
                inserted += 1
    return {"rows": len(rows), "inserted": inserted, "skipped_existing": len(rows) - inserted}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    from src.db.connection import close_pools, init_pools

    async def _main() -> dict:
        await init_pools(apply_schema_ddl=False)
        try:
            return await _run(Path(argv[1]))
        finally:
            await close_pools()

    print(json.dumps(asyncio.run(_main()), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
