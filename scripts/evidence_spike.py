"""SPEC-17 spike: provenance audit over existing location_evidence rows.

Measures how much of SPEC-06's publish contract (source_record_id,
source_table, confidence, coords, multi-source corroboration) the current
evidence already satisfies, to ground the go/no-go spike decision.
Read-only. Prints one JSON object.

Usage (inside scheduler/analyzer container):
    python3 evidence_spike.py
"""
from __future__ import annotations

import asyncio
import json


async def _main() -> dict:
    from src.db.connection import get_analyzer_pool

    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        total = await conn.fetchval("SELECT count(*) FROM location_evidence")
        with_record = await conn.fetchval(
            "SELECT count(*) FROM location_evidence WHERE source_record_id IS NOT NULL AND source_record_id <> ''"
        )
        with_table = await conn.fetchval(
            "SELECT count(*) FROM location_evidence WHERE source_table IS NOT NULL AND source_table <> ''"
        )
        with_conf = await conn.fetchval(
            "SELECT count(*) FROM location_evidence WHERE confidence > 0"
        )
        with_coords = await conn.fetchval(
            "SELECT count(*) FROM location_evidence WHERE lat IS NOT NULL AND lng IS NOT NULL"
        )
        status_rows = await conn.fetch(
            "SELECT status, count(*) AS n FROM location_evidence GROUP BY status ORDER BY n DESC"
        )
        entities_total = await conn.fetchval(
            "SELECT count(DISTINCT entity_id) FROM location_evidence"
        )
        entities_multi = await conn.fetchval(
            """
            SELECT count(*) FROM (
                SELECT entity_id FROM location_evidence
                GROUP BY entity_id HAVING count(DISTINCT source) >= 2
            ) s
            """
        )

    def pct(part) -> float:
        return round(100.0 * int(part) / int(total), 1) if total else 0.0

    return {
        "total_rows": int(total or 0),
        "pct_with_source_record_id": pct(with_record),
        "pct_with_source_table": pct(with_table),
        "pct_confidence_gt_0": pct(with_conf),
        "pct_with_coords": pct(with_coords),
        "status_distribution": {r["status"]: int(r["n"]) for r in status_rows},
        "entities_with_evidence": int(entities_total or 0),
        "entities_multi_source": int(entities_multi or 0),
        "pct_entities_multi_source": (
            round(100.0 * int(entities_multi) / int(entities_total), 1) if entities_total else 0.0
        ),
    }


def main() -> int:
    from src.db.connection import close_pools, init_pools

    async def _run() -> dict:
        await init_pools(apply_schema_ddl=False)
        try:
            return await _main()
        finally:
            await close_pools()

    print(json.dumps(asyncio.run(_run()), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
