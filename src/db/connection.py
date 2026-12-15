import asyncio
import os
import asyncpg
import logging
from pathlib import Path
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_analyzer_pool: asyncpg.Pool | None = None
_collector_pool: asyncpg.Pool | None = None

RETRY_DELAYS = [5, 10, 20, 40, 60]


class CollectorUnavailableError(RuntimeError):
    """Raised when optional collector reads cannot be performed."""


def _get_env(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"Missing required environment variable: {key}")
    return val


def _parse_dsn(dsn: str) -> dict:
    parsed = urlparse(dsn)
    host = parsed.hostname or "127.0.0.1"
    if host == "localhost":
        host = "127.0.0.1"
    return {
        "host": host,
        "port": parsed.port or 5432,
        "user": parsed.username or "collector",
        "password": parsed.password or "",
        "database": parsed.path.lstrip("/") or "postgres",
    }


async def _create_pool_once(params: dict, max_size: int, sslmode: str = "disable") -> asyncpg.Pool:
    min_size = max(1, max_size // 4)
    return await asyncpg.create_pool(
        **params,
        min_size=min_size,
        max_size=max_size,
        ssl=sslmode,
        command_timeout=300,
        server_settings={
            "application_name": os.getenv("ANALYZER_APP_NAME", "unifiedanalyzer"),
            "idle_in_transaction_session_timeout": os.getenv(
                "PG_IIT_TIMEOUT_MS", "300000"),  # 5 min — kills leaked IIT sessions
        },
    )


async def _create_pool_with_retry(params: dict, max_size: int, label: str) -> asyncpg.Pool:
    sslmode = os.getenv(f"{label.upper()}_DB_SSLMODE", "disable")
    attempt = 0
    while True:
        try:
            pool = await _create_pool_once(params, max_size, sslmode=sslmode)
            if attempt > 0:
                logger.info("Connected to %s after %d retries", label, attempt)
            return pool
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, ConnectionError) as e:
            if attempt == 0:
                logger.warning("Waiting for %s database (%s). Will retry quietly...", label, e.__class__.__name__)
            delay = RETRY_DELAYS[min(attempt, len(RETRY_DELAYS) - 1)]
            await asyncio.sleep(delay)
            attempt += 1


async def init_pools(apply_schema_ddl: bool = True) -> None:
    global _analyzer_pool, _collector_pool

    max_size = int(os.getenv("DB_MAX_POOL_SIZE", "10"))

    analyzer_params = _parse_dsn(_get_env("ANALYZER_DATABASE_URL"))
    _analyzer_pool = await _create_pool_with_retry(analyzer_params, max_size, "analyzer")

    collector_dsn = os.getenv("COLLECTOR_DATABASE_URL")
    require_collector = os.getenv("REQUIRE_COLLECTOR_DATABASE", "false").lower() in {
        "1",
        "true",
        "yes",
    }
    if collector_dsn:
        collector_params = _parse_dsn(collector_dsn)
        if require_collector:
            _collector_pool = await _create_pool_with_retry(collector_params, max_size, "collector")
        else:
            timeout = float(os.getenv("COLLECTOR_DB_INIT_TIMEOUT_SECONDS", "5"))
            try:
                _collector_pool = await asyncio.wait_for(
                    _create_pool_once(
                        collector_params, max_size,
                        sslmode=os.getenv("COLLECTOR_DB_SSLMODE", "disable"),
                    ),
                    timeout=timeout,
                )
            except Exception as e:  # noqa: BLE001 - collector is optional for analyzer uptime
                _collector_pool = None
                logger.warning(
                    "Collector database unavailable at startup (%s); analyzer will run degraded",
                    e.__class__.__name__,
                )
    elif require_collector:
        _collector_pool = await _create_pool_with_retry(
            _parse_dsn(_get_env("COLLECTOR_DATABASE_URL")),
            max_size,
            "collector",
        )
    else:
        _collector_pool = None
        logger.warning("COLLECTOR_DATABASE_URL is unset; analyzer will run without collector reads")

    if apply_schema_ddl:
        # apply_schema()'s DDL (CREATE EXTENSION/TABLE/INDEX IF NOT EXISTS) can
        # block for the full command_timeout if another connection holds a
        # conflicting lock (e.g. the live "serve" process mid-transaction).
        # One-off scripts that only need to read/write existing tables should
        # pass apply_schema_ddl=False to skip this — the schema is applied
        # once by `python -m src.main schema` / on "serve" startup.
        await apply_schema()
    logger.info("Database pools initialized")


async def apply_schema() -> None:
    schema_path = Path(__file__).parent / "schema.sql"
    sql = schema_path.read_text(encoding="utf-8")
    pool = get_analyzer_pool()
    # Schema DDL can include a large index build (e.g. a unique index on a
    # multi-million-row table) that far exceeds the pool's default command_timeout
    # (300s). Cancelling mid-build rolls it back and — on a restart-loop — never
    # completes, which previously crash-looped the API. Give schema application a
    # generous per-call timeout so heavy CREATE INDEX statements can finish.
    schema_timeout = int(os.getenv("SCHEMA_APPLY_TIMEOUT_SECONDS", "1800"))
    async with pool.acquire() as conn:
        await conn.execute(sql, timeout=schema_timeout)


async def close_pools() -> None:
    global _analyzer_pool, _collector_pool
    if _analyzer_pool:
        await _analyzer_pool.close()
        _analyzer_pool = None
    if _collector_pool:
        await _collector_pool.close()
        _collector_pool = None


def get_analyzer_pool() -> asyncpg.Pool:
    if _analyzer_pool is None:
        raise RuntimeError("Analyzer pool not initialized — call init_pools() first")
    return _analyzer_pool


def has_analyzer_pool() -> bool:
    return _analyzer_pool is not None


def get_collector_pool() -> asyncpg.Pool:
    if _collector_pool is None:
        raise CollectorUnavailableError("Collector pool not initialized - analyzer is running degraded")
    return _collector_pool


async def reconnect_collector_pool() -> bool:
    """Try to (re)create the collector pool if it is currently None.

    Called at the top of each incremental/full run so a startup timeout
    does not doom every subsequent run for the lifetime of the process.
    Returns True when a usable pool is available afterwards."""
    global _collector_pool
    if _collector_pool is not None:
        return True
    dsn = os.getenv("COLLECTOR_DATABASE_URL")
    if not dsn:
        return False
    timeout = float(os.getenv("COLLECTOR_DB_RECONNECT_TIMEOUT_SECONDS", "10"))
    try:
        params = _parse_dsn(dsn)
        max_size = int(os.getenv("DB_MAX_POOL_SIZE", "10"))
        _collector_pool = await asyncio.wait_for(
            _create_pool_once(
                params, max_size,
                sslmode=os.getenv("COLLECTOR_DB_SSLMODE", "disable"),
            ),
            timeout=timeout,
        )
        logger.info("Collector database reconnected (was unavailable at startup)")
        return True
    except Exception as e:  # noqa: BLE001
        logger.debug("Collector reconnect failed: %s", e.__class__.__name__)
        return False


def is_collector_unavailable_error(exc: BaseException) -> bool:
    """Return True for optional-upstream connectivity failures.

    SQL/query bugs such as UndefinedTableError should still fail the phase; this
    helper is intentionally limited to missing pools and connection-layer errors.
    """
    if isinstance(exc, CollectorUnavailableError):
        return True
    if isinstance(
        exc,
        (OSError, ConnectionError, TimeoutError, asyncio.TimeoutError, asyncpg.InterfaceError),
    ):
        return True
    name = exc.__class__.__name__.lower()
    return any(
        token in name
        for token in (
            "cannotconnect",
            "connectiondoesnotexist",
            "connectionfailure",
            "connectionrejected",
            "connectionreset",
            "connectionrefused",
        )
    )


def is_db_transient_error(exc: BaseException) -> bool:
    """Return True when the analyzer DB itself is temporarily unavailable.

    Covers Postgres startup/recovery states and connection-layer failures that
    are transient (the DB will come back) rather than logic bugs. Used to
    suppress Telegram error notifications for conditions that self-resolve.
    """
    if is_collector_unavailable_error(exc):
        return True
    msg = str(exc).lower()
    transient_phrases = (
        "the database system is starting up",
        "the database system is in recovery mode",
        "the database system is recovering",
        "database system is starting",
        "database is in recovery",
        "cannot connect to server",
        "connection refused",
        "server closed the connection unexpectedly",
        "terminating connection due to administrator command",
        "too many connections",
    )
    return any(phrase in msg for phrase in transient_phrases)


async def check_db_connectivity() -> bool:
    """Return whether the analyzer DB is usable.

    The collector DB is a read-only upstream. It may be absent without pausing
    the API or scheduler; collector-dependent phases handle their own skips.
    """
    try:
        if _analyzer_pool is None:
            return False
        async with _analyzer_pool.acquire(timeout=5) as conn:
            await conn.fetchval("SELECT 1")
        return True
    except Exception:
        return False
