"""SPEC-06 v1: location assertions aggregate + DB build round-trip."""
from __future__ import annotations

import os
import uuid

import pytest

from src.pipeline.location_assertions import aggregate_assertions, build_location_assertions

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)


def _row(entity, source="strava", table="strava_segment_efforts", lat=1.0, lng=2.0, label="Home", rec="r1"):
    return {
        "entity_id": entity, "source": source, "source_table": table,
        "evidence_type": "segment_start", "lat": lat, "lng": lng,
        "label": label, "source_record_id": rec,
    }


def test_aggregate_threshold_coords_and_label():
    rows = [_row("e1", rec=f"r{i}") for i in range(6)] + [_row("e2", rec=f"s{i}") for i in range(4)]
    rows.append(_row("e1", lat=None, rec="nocrd"))
    out = aggregate_assertions(rows)
    assert len(out) == 1
    a = out[0]
    assert a["entity_id"] == "e1" and a["producer"] == "strava"
    assert a["support_rows"] == 6 and a["label"] == "Home"
    assert a["lat"] == 1.0 and a["lng"] == 2.0
    assert a["distinct_sources"] == 1 and a["multi_source"] is False
    assert a["provenance"]["source_tables"] == ["strava_segment_efforts"]
    assert a["provenance"]["sample_record_ids"] == [f"r{i}" for i in range(6)]


def test_aggregate_multi_source_tables_flag():
    rows = [_row("e1", table="strava_segment_efforts", rec="a1"),
            _row("e1", table="strava_activities", rec="a2"),
            _row("e1", rec="a3"), _row("e1", rec="a4"), _row("e1", rec="a5")]
    out = aggregate_assertions(rows)
    assert len(out) == 1
    assert out[0]["distinct_sources"] == 2
    assert out[0]["multi_source"] is True


@pytest.mark.asyncio
async def test_build_writes_assertion_for_seeded_entity():
    import asyncpg

    from src.db.connection import close_pools, init_pools

    try:
        probe = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await probe.fetchval("SELECT 1")
        await probe.close()
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    tag = uuid.uuid4().hex[:8]
    await init_pools(apply_schema_ddl=False)
    conn = await asyncpg.connect(_ANALYZER_URL, timeout=5.0)
    entity = None
    try:
        entity = await conn.fetchval("INSERT INTO entities DEFAULT VALUES RETURNING id::text")
        for i in range(6):
            await conn.execute(
                """
                INSERT INTO location_evidence
                    (evidence_key, entity_id, source, evidence_type, source_table,
                     source_record_id, lat, lng, label, confidence)
                VALUES ($1, $2::uuid, 'strava', 'segment_start', 'strava_segment_efforts',
                        $3, 1.35, 103.8, 'Home', 0.9)
                """,
                f"{tag}-{i}".ljust(64, "0")[:64], entity, f"rec-{tag}-{i}",
            )
        stats = await build_location_assertions()
        assert stats["assertions_written"] >= 1
        row = await conn.fetchrow(
            "SELECT support_rows, producer, label FROM location_assertions WHERE entity_id=$1::uuid",
            entity,
        )
        assert row is not None
        assert row["support_rows"] >= 6 and row["producer"] == "strava" and row["label"] == "Home"
    finally:
        if entity:
            await conn.execute("DELETE FROM entities WHERE id=$1::uuid", entity)
        await conn.close()
        await close_pools()
