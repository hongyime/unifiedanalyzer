"""SPEC-10 v1: face_clusters lifecycle column defaults to 'candidate'."""
from __future__ import annotations

import os

import pytest

_ANALYZER_URL = os.getenv(
    "ANALYZER_DATABASE_URL",
    "postgres://collector:collector@localhost:5500/unifiedanalyzer",
)


@pytest.mark.asyncio
async def test_ensure_schema_lifecycle_defaults_candidate():
    import asyncpg

    from src.pipeline.face_clustering import _ensure_schema

    try:
        conn = await asyncpg.connect(_ANALYZER_URL, timeout=3.0)
        await conn.fetchval("SELECT 1")
    except Exception:
        pytest.skip("Analyzer DB not reachable")
    created_schema = created_faces = False
    try:
        if await conn.fetchval("SELECT to_regclass('facetracker.faces')") is None:
            created_schema = await conn.fetchval(
                "SELECT count(*) FROM information_schema.schemata WHERE schema_name='facetracker'"
            ) == 0
            await conn.execute("CREATE SCHEMA IF NOT EXISTS facetracker")
            await conn.execute("CREATE TABLE IF NOT EXISTS facetracker.faces (id INTEGER)")
            created_faces = True
        await _ensure_schema(conn)
        col = await conn.fetchval(
            """
            SELECT data_type FROM information_schema.columns
            WHERE table_schema='facetracker' AND table_name='face_clusters'
              AND column_name='lifecycle'
            """
        )
        assert col is not None
        lifecycle = await conn.fetchval(
            """
            INSERT INTO facetracker.face_clusters (cluster_id, size)
            VALUES (987654321, 1)
            ON CONFLICT (cluster_id) DO UPDATE SET size = EXCLUDED.size
            RETURNING lifecycle
            """
        )
        assert lifecycle == "candidate"
    finally:
        await conn.execute("DELETE FROM facetracker.face_clusters WHERE cluster_id = 987654321")
        if created_schema:
            await conn.execute("DROP TABLE IF EXISTS facetracker.face_clusters")
        if created_faces:
            await conn.execute("DROP TABLE IF EXISTS facetracker.faces")
        if created_schema:
            await conn.execute("DROP SCHEMA IF EXISTS facetracker CASCADE")
        await conn.close()


def test_cluster_lifecycle_allows_matrix(monkeypatch):
    from src.pipeline.face_clustering import cluster_lifecycle_allows

    monkeypatch.delenv("FACE_CLUSTER_REQUIRE_CONFIRMED", raising=False)
    assert cluster_lifecycle_allows("candidate") is True
    assert cluster_lifecycle_allows("confirmed") is True
    assert cluster_lifecycle_allows(None) is True  # pre-lifecycle rows
    assert cluster_lifecycle_allows("rejected") is False
    assert cluster_lifecycle_allows("retired") is False

    monkeypatch.setenv("FACE_CLUSTER_REQUIRE_CONFIRMED", "1")
    assert cluster_lifecycle_allows("confirmed") is True
    assert cluster_lifecycle_allows("candidate") is False
    assert cluster_lifecycle_allows("rejected") is False
