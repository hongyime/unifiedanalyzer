"""SPEC-01: merge decision ledger record + reversal (deterministic path)."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone

import pytest

from src.pipeline.merge_decisions import _jsonable, record_merge_decision

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)


def test_jsonable_converts_uuid_datetime_nested():
    u = uuid.uuid4()
    out = _jsonable({"id": u, "at": datetime(2026, 12, 13, tzinfo=timezone.utc), "xs": [u]})
    assert out["id"] == str(u)
    assert out["at"] == "2026-12-13T00:00:00+00:00"
    assert out["xs"] == [str(u)]


@pytest.mark.asyncio
async def test_record_rejects_survivor_as_loser():
    class _NoConn:
        async def fetchval(self, *a, **k):  # pragma: no cover - must not be reached
            raise AssertionError("validation must happen before SQL")

    with pytest.raises(ValueError):
        await record_merge_decision(
            _NoConn(), kind="deterministic_exact_handle",
            survivor_id="11111111-1111-1111-1111-111111111111",
            loser_ids=["11111111-1111-1111-1111-111111111111"],
            handle="x", moved_links={}, loser_snapshots={},
        )


@pytest.mark.asyncio
async def test_converge_records_decision_and_reversal_restores_links():
    import asyncpg

    from src.db.connection import close_pools, init_pools
    from src.pipeline.deterministic_merge import converge_deterministic_pairs
    from src.pipeline.merge_decisions import reverse_merge_decision

    try:
        probe = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await probe.fetchval("SELECT 1")
        await probe.close()
    except Exception:
        pytest.skip("Analyzer DB not reachable")

    handle = f"gold{uuid.uuid4().hex[:10]}"
    rec1, rec2 = f"tl-{handle}-1", f"tl-{handle}-2"
    await init_pools(apply_schema_ddl=False)
    conn = await asyncpg.connect(_ANALYZER_URL, timeout=5.0)
    e1 = e2 = None
    try:
        e1 = await conn.fetchval("INSERT INTO entities DEFAULT VALUES RETURNING id::text")
        e2 = await conn.fetchval("INSERT INTO entities DEFAULT VALUES RETURNING id::text")
        await conn.execute(
            "INSERT INTO entity_platform_links (entity_id, source, platform_id, platform_username) VALUES ($1::uuid,'instagram',$2,$3)",
            e1, f"ig-{handle}", handle,
        )
        await conn.execute(
            "INSERT INTO entity_platform_links (entity_id, source, platform_id, platform_username) VALUES ($1::uuid,'x',$2,$3)",
            e2, f"x-{handle}", handle.upper(),
        )
        from src.pipeline.timeline_builder import ensure_timeline_partitions

        await ensure_timeline_partitions()
        for ent, rec in ((e1, rec1), (e2, rec2)):
            await conn.execute(
                "INSERT INTO timeline_events (entity_id, source, event_type, source_record_id, occurred_at) VALUES ($1::uuid,'instagram','post',$2,NOW())",
                ent, rec,
            )
        stats = await converge_deterministic_pairs(limit=1000)
        assert stats["handles_converged"] >= 1

        survivor = e1 if await conn.fetchval("SELECT 1 FROM entities WHERE id=$1::uuid", e1) else e2
        loser = e2 if survivor == e1 else e1
        assert await conn.fetchval("SELECT 1 FROM entities WHERE id=$1::uuid", loser) is None
        decision = await conn.fetchrow(
            "SELECT id::text AS id, survivor_id::text AS survivor_id FROM merge_decisions WHERE handle=$1 ORDER BY created_at DESC LIMIT 1",
            handle,
        )
        assert decision is not None and decision["survivor_id"] == survivor
        # Both timeline artifacts were retargeted to the survivor at merge.
        for rec in (rec1, rec2):
            owner = await conn.fetchval(
                "SELECT entity_id::text FROM timeline_events WHERE source_record_id=$1", rec
            )
            assert owner == survivor

        from src.db.connection import get_analyzer_pool

        pool = get_analyzer_pool()
        async with pool.acquire() as pconn:
            result = await reverse_merge_decision(pconn, decision["id"])
        assert result["entities_restored"] == 1
        assert result["links_restored"] == 1
        assert await conn.fetchval("SELECT 1 FROM entities WHERE id=$1::uuid", loser) is not None
        loser_links = await conn.fetchval(
            "SELECT count(*) FROM entity_platform_links WHERE entity_id=$1::uuid", loser
        )
        assert loser_links == 1
        assert result["artifacts_restored"] >= 1
        loser_rec = rec1 if loser == e1 else rec2
        survivor_rec = rec2 if loser == e1 else rec1
        owner_loser = await conn.fetchval(
            "SELECT entity_id::text FROM timeline_events WHERE source_record_id=$1", loser_rec
        )
        owner_survivor = await conn.fetchval(
            "SELECT entity_id::text FROM timeline_events WHERE source_record_id=$1", survivor_rec
        )
        assert owner_loser == loser
        assert owner_survivor == survivor
        assert await conn.fetchval(
            "SELECT reversed_at IS NOT NULL FROM merge_decisions WHERE id=$1::uuid", decision["id"]
        )
        async with pool.acquire() as pconn:
            with pytest.raises(ValueError, match="already reversed"):
                await reverse_merge_decision(pconn, decision["id"])
    finally:
        await conn.execute(
            "DELETE FROM timeline_events WHERE source_record_id IN ($1, $2)", rec1, rec2
        )
        await conn.execute("DELETE FROM merge_decisions WHERE handle=$1", handle)
        for e in (e1, e2):
            if e:
                await conn.execute("DELETE FROM entities WHERE id=$1::uuid", e)
        await conn.close()
        await close_pools()
