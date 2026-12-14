"""SPEC-06 v1: per-entity location assertions from location_evidence.

Spike (docs/research/08-spec17-spike-2026-12-14.md) found provenance fields
100% complete but zero multi-source entities, so v1 corroboration is
within-producer volume: an assertion publishes when an entity has
>= MIN_SUPPORT_ROWS coord-bearing evidence rows from one producer.
distinct_sources counts distinct source_tables; multi_source is a
strengthening flag, not a gate.
"""
from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict

from src.db.connection import get_analyzer_pool

logger = logging.getLogger(__name__)


def _min_support_rows() -> int:
    try:
        return max(1, int(os.getenv("LOCATION_ASSERTION_MIN_ROWS", "5")))
    except (TypeError, ValueError):
        return 5


def aggregate_assertions(rows: list[dict], *, min_rows: int | None = None) -> list[dict]:
    threshold = _min_support_rows() if min_rows is None else int(min_rows)
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("lat") is None or r.get("lng") is None or not r.get("entity_id"):
            continue
        grouped[(str(r["entity_id"]), str(r.get("source") or ""))].append(r)

    assertions: list[dict] = []
    for (entity_id, producer), items in sorted(grouped.items()):
        if len(items) < threshold:
            continue
        labels = Counter(str(i["label"]) for i in items if i.get("label"))
        label = sorted(labels.items(), key=lambda kv: (-kv[1], kv[0]))[0][0] if labels else None
        source_tables = sorted({str(i["source_table"]) for i in items if i.get("source_table")})
        assertions.append(
            {
                "entity_id": entity_id,
                "assertion_type": "location_cluster",
                "producer": producer,
                "label": label,
                "lat": round(sum(float(i["lat"]) for i in items) / len(items), 6),
                "lng": round(sum(float(i["lng"]) for i in items) / len(items), 6),
                "support_rows": len(items),
                "distinct_sources": len(source_tables),
                "multi_source": len(source_tables) >= 2,
                "provenance": {
                    "source_tables": source_tables,
                    "evidence_types": sorted(
                        {str(i["evidence_type"]) for i in items if i.get("evidence_type")}
                    ),
                    "sample_record_ids": [
                        str(i["source_record_id"]) for i in items[:10] if i.get("source_record_id")
                    ],
                    "rows": len(items),
                },
            }
        )
    return assertions


async def build_location_assertions() -> dict:
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        rows = [dict(r) for r in await conn.fetch(
            """
            SELECT entity_id::text AS entity_id, source, source_table,
                   evidence_type, lat, lng, label, source_record_id
            FROM location_evidence
            WHERE lat IS NOT NULL AND lng IS NOT NULL
            """
        )]
        assertions = aggregate_assertions(rows)
        async with conn.transaction():
            for a in assertions:
                await conn.execute(
                    """
                    INSERT INTO location_assertions
                        (entity_id, assertion_type, producer, label, lat, lng,
                         support_rows, distinct_sources, multi_source, provenance)
                    VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
                    ON CONFLICT (entity_id, assertion_type, producer) DO UPDATE SET
                        label = EXCLUDED.label,
                        lat = EXCLUDED.lat,
                        lng = EXCLUDED.lng,
                        support_rows = EXCLUDED.support_rows,
                        distinct_sources = EXCLUDED.distinct_sources,
                        multi_source = EXCLUDED.multi_source,
                        provenance = EXCLUDED.provenance,
                        updated_at = NOW()
                    """,
                    a["entity_id"], a["assertion_type"], a["producer"], a["label"],
                    a["lat"], a["lng"], a["support_rows"], a["distinct_sources"],
                    a["multi_source"], json.dumps(a["provenance"]),
                )
    stats = {
        "evidence_rows": len(rows),
        "entities_scanned": len({r["entity_id"] for r in rows}),
        "assertions_written": len(assertions),
    }
    logger.info("location_assertions: %s", stats)
    return stats
