"""Bounded per-source raw collector queries for the data-quality ledger."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

import asyncpg

logger = logging.getLogger(__name__)

SKIP_TABLES = {"media_items", "browser_ingest_events"}
QUERY_TIMEOUT = "10s"


@dataclass(frozen=True, slots=True)
class RawSourceQueryResult:
    table: str
    count: int = 0
    latest: datetime | None = None
    timed_out: bool = False


async def fetch_raw_source_query_results(
    conn: asyncpg.Connection,
    source: str,
    available_tables: set[str],
    lookback_hours: int,
    raw_source_queries: dict[str, tuple[tuple[str, str, tuple[object, ...]], ...]],
) -> list[RawSourceQueryResult]:
    """Fetch source-only tables, returning per-table results and timeouts."""
    results: list[RawSourceQueryResult] = []
    for table, sql, args in raw_source_queries.get(source, ()):
        if table in SKIP_TABLES or table not in available_tables:
            continue
        try:
            async with conn.transaction():
                await conn.execute(f"SET LOCAL statement_timeout = '{QUERY_TIMEOUT}'")
                row = await conn.fetchrow(sql, *args, lookback_hours)
        except (asyncpg.QueryCanceledError, TimeoutError):
            logger.warning("ledger raw query timed out source=%s table=%s", source, table)
            results.append(RawSourceQueryResult(table=table, timed_out=True))
            continue
        if row is None:
            results.append(RawSourceQueryResult(table=table))
            continue
        latest = row["latest"]
        results.append(
            RawSourceQueryResult(
                table=table,
                count=int(row["count"] or 0),
                latest=latest if isinstance(latest, datetime) else None,
            )
        )
    return results
