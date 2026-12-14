"""SPEC-01: merge decision ledger + reversal (deterministic path).

converge_deterministic_pairs records one decision per converged handle in
the same transaction as the merge: survivor, losers, moved link ids, a
full loser-entity row snapshot, and per-loser artifact row ids (capped
per table; truncated tables are skipped on reversal). reverse_merge_decision
restores loser rows (original UUIDs), moves recorded links back, and moves
recorded artifact rows back to the loser (guarded on still pointing at the
survivor). Behavioral profiles are consumed by the merge (deleted/moved)
and are not restored.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

ARTIFACT_TABLES = (
    "timeline_events",
    "alerts",
    "identity_signals",
    "entity_faces",
    "location_evidence",
)


def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    return obj


async def record_merge_decision(
    conn,
    *,
    kind: str,
    survivor_id,
    loser_ids,
    handle: str | None,
    moved_links: dict,
    loser_snapshots: dict,
    artifact_ids: dict | None = None,
    artifact_truncated: bool = False,
    rule_version: str = "v1",
) -> str:
    survivor = str(survivor_id)
    losers = [str(x) for x in loser_ids]
    if not losers:
        raise ValueError("merge decision requires at least one loser entity")
    if survivor in losers:
        raise ValueError("survivor cannot also be a loser")
    return await conn.fetchval(
        """
        INSERT INTO merge_decisions
            (kind, rule_version, survivor_id, loser_ids, handle, moved_links,
             loser_snapshots, artifact_ids, artifact_truncated)
        VALUES ($1, $2, $3::uuid, $4::jsonb, $5, $6::jsonb, $7::jsonb, $8::jsonb, $9)
        RETURNING id::text
        """,
        kind,
        rule_version,
        survivor,
        json.dumps(_jsonable(losers)),
        handle,
        json.dumps(_jsonable(moved_links)),
        json.dumps(_jsonable(loser_snapshots)),
        json.dumps(_jsonable(artifact_ids or {})),
        bool(artifact_truncated),
    )


_TIMESTAMPTZ_COLS = {"created_at", "updated_at", "last_seen_at"}


def _insert_values(snapshot: dict) -> list:
    values = []
    for col, v in snapshot.items():
        if isinstance(v, (dict, list)):
            values.append(json.dumps(v))
        elif col in _TIMESTAMPTZ_COLS and isinstance(v, str):
            values.append(datetime.fromisoformat(v))
        elif col == "id" and isinstance(v, str):
            try:
                values.append(uuid.UUID(v))
            except ValueError:
                values.append(v)
        else:
            values.append(v)
    return values


async def reverse_merge_decision(conn, decision_id: str) -> dict:
    """Restore loser entities, link membership, and recorded artifact rows."""
    entities_restored = 0
    links_restored = 0
    artifacts_restored = 0
    artifacts_skipped_tables = 0
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT * FROM merge_decisions WHERE id = $1::uuid FOR UPDATE",
            decision_id,
        )
        if row is None:
            raise ValueError(f"unknown merge decision: {decision_id}")
        if row["kind"] == "reversal":
            raise ValueError("a reversal decision cannot itself be reversed")
        if row["reversed_at"] is not None:
            raise ValueError(f"merge decision already reversed: {decision_id}")
        moved_links = row["moved_links"] if isinstance(row["moved_links"], dict) else json.loads(row["moved_links"] or "{}")
        snapshots = row["loser_snapshots"] if isinstance(row["loser_snapshots"], dict) else json.loads(row["loser_snapshots"] or "{}")
        artifact_ids = row["artifact_ids"] if isinstance(row["artifact_ids"], dict) else json.loads(row["artifact_ids"] or "{}")
        survivor_id = str(row["survivor_id"]) if row["survivor_id"] else None
        for loser_id, snapshot in snapshots.items():
            if not snapshot:
                continue
            cols = list(snapshot.keys())
            placeholders = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
            inserted = await conn.fetchval(
                f"INSERT INTO entities ({', '.join(cols)}) VALUES ({placeholders}) "
                "ON CONFLICT (id) DO NOTHING RETURNING id::text",
                *_insert_values(snapshot),
            )
            if inserted:
                entities_restored += 1
            link_ids = moved_links.get(loser_id) or []
            if link_ids:
                moved = await conn.fetchval(
                    """
                    WITH updated AS (
                        UPDATE entity_platform_links
                        SET entity_id = $1::uuid, updated_at = NOW()
                        WHERE id = ANY($2::uuid[]) AND entity_id = $3::uuid
                        RETURNING 1 AS x
                    )
                    SELECT count(*) FROM updated
                    """,
                    loser_id,
                    [str(x) for x in link_ids],
                    survivor_id,
                )
                links_restored += int(moved or 0)
            for table, payload in (artifact_ids.get(loser_id) or {}).items():
                if table not in ARTIFACT_TABLES or not isinstance(payload, dict) or payload.get("truncated"):
                    artifacts_skipped_tables += 1
                    continue
                ids = payload.get("ids") or []
                if not ids:
                    continue
                moved_n = await conn.fetchval(
                    f"""
                    WITH updated AS (
                        UPDATE {table}
                        SET entity_id = $1::uuid
                        WHERE id = ANY($2::uuid[]) AND entity_id = $3::uuid
                        RETURNING 1 AS x
                    )
                    SELECT count(*) FROM updated
                    """,
                    loser_id,
                    [str(x) for x in ids],
                    survivor_id,
                )
                artifacts_restored += int(moved_n or 0)
        await conn.execute(
            "UPDATE merge_decisions SET reversed_at = NOW() WHERE id = $1::uuid",
            decision_id,
        )
        reversal_id = await conn.fetchval(
            """
            INSERT INTO merge_decisions (kind, survivor_id, loser_ids, handle, reversal_of)
            VALUES ('reversal', $1::uuid, $2::jsonb, $3, $4::uuid)
            RETURNING id::text
            """,
            survivor_id,
            row["loser_ids"] if isinstance(row["loser_ids"], str) else json.dumps(row["loser_ids"]),
            row["handle"],
            decision_id,
        )
    return {
        "decision_id": str(decision_id),
        "reversal_id": reversal_id,
        "entities_restored": entities_restored,
        "links_restored": links_restored,
        "artifacts_restored": artifacts_restored,
        "artifacts_skipped_tables": artifacts_skipped_tables,
    }
