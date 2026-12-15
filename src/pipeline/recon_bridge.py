"""SpiderFoot recon_observations -> analyzer identity_signals bridge.

Reads from `collector.recon_observations` (via the analyzer's collector pool)
and writes weak `identity_signals` rows into the analyzer DB, joined to
`entities` first by (scope.platform, scope.platform_user_id) against
`entity_platform_links(source, platform_id)`, falling back to
case-insensitive `platform_username` (active links only; ambiguous
matches emit nothing).

**Scheduler-integrated and manually operable.** Run manually via:

    python -m src.pipeline.recon_bridge --dry-run   # report only
    python -m src.pipeline.recon_bridge             # write signals

Design notes:
    * Emits weak signals (confidence <= 0.5). The existing
      `identity_truth.promote_spiderfoot_truth` treats spiderfoot rows as
      leads that require an independent hard signal to reach `auto_truth`.
    * Idempotent: skips signals whose (source_table, source_record_id)
      already exist. No unique-index dependency (identity_signals has no
      such constraint upstream).
    * Bounded: --limit caps input rows per run (default 500) so an
      operator can always dry-run first and control scale.
    * Safe by default: only bridges username-typed recon_targets whose
      target_value matches an existing entity_platform_link. Orphan
      observations (no matching entity) are skipped and counted.

Bridged observation types -> analyzer signal_type:

    ACCOUNT_EXTERNAL_OWNED  -> cross_platform_link       (URL of discovered account)
    USERNAME                 -> cross_platform_username   (only if != target_value)
    EMAILADDR                -> email_lead                (weak; needs corroboration)
    HUMAN_NAME               -> name_lead                 (weak)
    INTERNET_NAME            -> domain_lead               (weak)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.db.connection import (
    close_pools,
    get_analyzer_pool,
    get_collector_pool,
    init_pools,
)

logger = logging.getLogger(__name__)

# Observation-type -> (signal_type, base_confidence)
# Confidence is intentionally weak; identity_truth requires independent hard
# corroboration before promotion.
_TYPE_MAP: dict[str, tuple[str, float]] = {
    "ACCOUNT_EXTERNAL_OWNED": ("cross_platform_link", 0.5),
    "SIMILAR_ACCOUNT_EXTERNAL": ("cross_platform_link", 0.25),
    "USERNAME": ("cross_platform_username", 0.4),
    "EMAILADDR": ("email_lead", 0.4),
    "HUMAN_NAME": ("name_lead", 0.4),
    "Human Name": ("name_lead", 0.4),
    "INTERNET_NAME": ("domain_lead", 0.3),
    "Internet Name": ("domain_lead", 0.3),
}

# Observations echoed by SpiderFoot's UI/seed injector are just the target
# value being re-emitted. Never bridge these — they carry no new information.
_ECHO_MODULES = {"SpiderFoot UI", "sfp__stor_stdout"}

DOMAIN_OBSERVATION_TYPES = (
    "INTERNET_NAME",
    "Internet Name",
    "Domain Name",
    "Domain Name (Parent)",
    "Internet Name - Unresolved",
)
_DOMAIN_TARGET_TYPES = {"domain"}
_DOMAIN_VALUE_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")


def normalize_domain(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if "://" in text:
        text = text.split("://", 1)[1]
    text = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    if text.startswith("["):
        return None
    host = text.split(":", 1)[0].strip().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host or _IPV4_RE.match(host) or ":" in host:
        return None
    if not _DOMAIN_VALUE_RE.match(host):
        return None
    return host


async def resolve_domain_entity(analyzer_conn, domain: str | None) -> str | None:
    normalized = normalize_domain(domain)
    if normalized is None:
        return None
    rows = await analyzer_conn.fetch(
        """
        SELECT DISTINCT entity_id::text AS entity_id
        FROM entity_platform_links
        WHERE retracted_at IS NULL
          AND (
              lower(platform_username) = $1
              OR lower(platform_name) = $1
          )
        LIMIT 2
        """,
        normalized,
    )
    return str(rows[0]["entity_id"]) if len(rows) == 1 else None

# Extract URL from ACCOUNT_EXTERNAL_OWNED payloads that look like
# "SiteName (Category: cat)\n<SFURL>https://...</SFURL>"
_SFURL_RE = re.compile(r"<SFURL>([^<]+)</SFURL>")
_CURSOR_KEY = "recon_bridge_keyset"
_ZERO_UUID = "00000000-0000-0000-0000-000000000000"
_INITIAL_FIRST_SEEN_AT = datetime(2026, 11, 30, tzinfo=timezone.utc)


@dataclass(frozen=True, slots=True)
class ReconCursor:
    first_seen_at: datetime
    observation_id: str


def _initial_cursor() -> ReconCursor:
    return ReconCursor(_INITIAL_FIRST_SEEN_AT, _ZERO_UUID)


def _cursor_payload(cursor: ReconCursor) -> dict[str, str]:
    return {
        "first_seen_at": cursor.first_seen_at.isoformat(),
        "observation_id": cursor.observation_id,
    }


def _parse_datetime(value: datetime | str) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _extract_value(obs_type: str, raw_value: str) -> str:
    """Return the canonical link/value for an observation."""
    if obs_type in {"ACCOUNT_EXTERNAL_OWNED", "SIMILAR_ACCOUNT_EXTERNAL"}:
        match = _SFURL_RE.search(raw_value or "")
        if match:
            return match.group(1).strip()
    return (raw_value or "").strip()


async def _load_cursor(analyzer_conn) -> ReconCursor | None:
    raw = await analyzer_conn.fetchval(
        "SELECT value FROM pipeline_state WHERE key = $1",
        _CURSOR_KEY,
    )
    if raw is None:
        return None
    try:
        payload = json.loads(raw)
        first_seen_at = _parse_datetime(payload["first_seen_at"])
        observation_id = str(payload["observation_id"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        logger.warning("recon_bridge keyset cursor is invalid; restarting from initial cursor")
        return None
    return ReconCursor(first_seen_at, observation_id)


async def _store_cursor(analyzer_conn, cursor: ReconCursor) -> None:
    await analyzer_conn.execute(
        """
        INSERT INTO pipeline_state (key, value, updated_at)
        VALUES ($1, $2, NOW())
        ON CONFLICT (key) DO UPDATE
        SET value = EXCLUDED.value, updated_at = NOW()
        """,
        _CURSOR_KEY,
        json.dumps(_cursor_payload(cursor)),
    )


async def _fetch_recon_rows(
    collector_conn,
    cursor: ReconCursor,
    limit: int,
) -> list[dict[str, Any]]:
    rows = await collector_conn.fetch(
        """
        SELECT ro.id::text        AS obs_id,
               ro.target_id::text AS target_id,
               ro.module          AS module,
               ro.observation_type AS observation_type,
               ro.value           AS value,
               ro.confidence      AS confidence,
               ro.raw_json        AS raw_json,
               ro.first_seen_at   AS first_seen_at,
               rt.target_type     AS target_type,
               rt.target_value    AS target_value,
               rt.scope_json      AS scope_json
        FROM recon_observations ro
        JOIN recon_targets rt ON rt.id = ro.target_id
        WHERE (ro.first_seen_at, ro.id) > ($1::timestamptz, $2::uuid)
          AND (
              (rt.target_type = 'username' AND ro.observation_type = ANY($3::text[]))
              OR (rt.target_type = 'domain' AND ro.observation_type = ANY($6::text[]))
          )
          AND ro.module <> ALL($4::text[])
        ORDER BY ro.first_seen_at, ro.id
        LIMIT $5
        """,
        cursor.first_seen_at,
        cursor.observation_id,
        list(_TYPE_MAP.keys()),
        list(_ECHO_MODULES),
        max(1, int(limit)),
        list(DOMAIN_OBSERVATION_TYPES),
    )
    return [dict(r) for r in rows]


def _row_cursor(row: dict[str, Any]) -> ReconCursor:
    first_seen_at = row["first_seen_at"]
    return ReconCursor(
        _parse_datetime(first_seen_at if isinstance(first_seen_at, datetime) else str(first_seen_at)),
        str(row["obs_id"]),
    )


async def _resolve_entity(analyzer_conn, target_value: str) -> str | None:
    """Look up entity_id via active entity_platform_links by username (ci).

    Ambiguous (username owned by >1 entity) returns None rather than an
    arbitrary first row.
    """
    rows = await analyzer_conn.fetch(
        """
        SELECT DISTINCT entity_id::text AS entity_id
        FROM entity_platform_links
        WHERE retracted_at IS NULL
          AND platform_username IS NOT NULL
          AND lower(platform_username) = lower($1)
        LIMIT 2
        """,
        target_value,
    )
    if len(rows) != 1:
        if len(rows) > 1:
            logger.debug("recon_bridge username %r ambiguous across entities", target_value)
        return None
    return str(rows[0]["entity_id"])


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _scope_identity(row: dict[str, Any]) -> tuple[str | None, str | None]:
    """(platform, platform_user_id) from scope_json, else raw_json identity.

    Collector seeds carry platform/platform_user_id/username in
    recon_targets.scope_json; newer observations also merge the same
    identity into raw_json at store time. Either source is accepted.
    """
    for source in (_as_dict(row.get("scope_json")), _as_dict(row.get("raw_json"))):
        platform = str(source.get("platform") or "").strip() or None
        puid = source.get("platform_user_id", source.get("platform_id"))
        puid = str(puid).strip() if puid is not None and str(puid).strip() else None
        if platform and puid:
            return platform, puid
    return None, None


async def _resolve_by_platform_id(
    analyzer_conn, platform: str, platform_user_id: str
) -> tuple[str | None, bool]:
    """(entity_id, ambiguous) via active links on (source, platform_id)."""
    rows = await analyzer_conn.fetch(
        """
        SELECT DISTINCT entity_id::text AS entity_id
        FROM entity_platform_links
        WHERE retracted_at IS NULL
          AND lower(source) = lower($1)
          AND platform_id = $2
        LIMIT 2
        """,
        platform,
        platform_user_id,
    )
    if len(rows) == 1:
        return str(rows[0]["entity_id"]), False
    return None, len(rows) > 1


async def _resolve_scoped(
    analyzer_conn, target_value: str, platform: str | None, platform_user_id: str | None
) -> tuple[str | None, str]:
    """Resolve with platform_id precedence; method in
    platform_id|username|ambiguous|none. Ambiguity emits nothing."""
    if platform and platform_user_id:
        entity_id, ambiguous = await _resolve_by_platform_id(
            analyzer_conn, platform, platform_user_id
        )
        if entity_id:
            return entity_id, "platform_id"
        if ambiguous:
            return None, "ambiguous"
    entity_id = await _resolve_entity(analyzer_conn, target_value)
    return (entity_id, "username") if entity_id else (None, "none")


async def _already_bridged(analyzer_conn, obs_ids: list[str]) -> set[str]:
    unique_obs_ids = list(dict.fromkeys(obs_ids))
    if not unique_obs_ids:
        return set()
    rows = await analyzer_conn.fetch(
        """
        SELECT source_record_id
        FROM identity_signals
        WHERE source_table = 'recon_observations'
          AND source_record_id = ANY($1::text[])
        """,
        unique_obs_ids,
    )
    return {str(row["source_record_id"]) for row in rows}


async def _insert_signal(
    analyzer_conn,
    *,
    entity_id: str,
    signal_type: str,
    value: str,
    confidence: float,
    obs_id: str,
    metadata: dict[str, Any],
) -> None:
    await analyzer_conn.execute(
        """
        INSERT INTO identity_signals (
            entity_id, signal_type, source_platform, source_table,
            source_record_id, value, confidence, metadata
        )
        VALUES ($1::uuid, $2, 'spiderfoot', 'recon_observations',
                $3, $4, $5, $6::jsonb)
        """,
        entity_id,
        signal_type,
        obs_id,
        value,
        confidence,
        json.dumps(metadata, default=str),
    )


async def bridge_recon_observations(
    *,
    dry_run: bool = True,
    limit: int = 500,
    since_first_seen_at: datetime | str | None = None,
    since_observation_id: str | None = None,
) -> dict[str, Any]:
    """Bridge collector recon_observations into analyzer identity_signals.

    Returns a JSON-friendly summary. When ``dry_run`` is True, no rows are
    written.
    """
    collector_pool = get_collector_pool()
    analyzer_pool = get_analyzer_pool()
    explicit_since = since_first_seen_at is not None or since_observation_id is not None
    if explicit_since and (since_first_seen_at is None or since_observation_id is None):
        raise ValueError("since_first_seen_at and since_observation_id must be provided together")

    if explicit_since:
        cursor = ReconCursor(
            _parse_datetime(since_first_seen_at),
            str(since_observation_id),
        )
    else:
        async with analyzer_pool.acquire() as an_conn:
            cursor = await _load_cursor(an_conn) or _initial_cursor()

    async with collector_pool.acquire() as coll_conn:
        rows = await _fetch_recon_rows(coll_conn, cursor, limit)

    inserted = 0
    orphaned = 0
    ambiguous = 0
    resolved_by_platform_id = 0
    resolved_by_username = 0
    already = 0
    skipped_echo = 0  # kept for future filtering; SQL already excludes
    insert_failures = 0
    per_type: dict[str, int] = {}
    samples: list[dict[str, Any]] = []

    async with analyzer_pool.acquire() as an_conn:
        already_bridged_ids = await _already_bridged(an_conn, [str(row["obs_id"]) for row in rows])
        inserted_this_batch: set[str] = set()
        for row in rows:
            obs_id = str(row["obs_id"])
            obs_type = str(row.get("observation_type") or "")
            module = str(row.get("module") or "")
            if module in _ECHO_MODULES:
                skipped_echo += 1
                continue
            target_type = str(row.get("target_type") or "")
            resolution = "domain"
            if target_type == "domain":
                if obs_type not in DOMAIN_OBSERVATION_TYPES:
                    continue
                domain = normalize_domain(row.get("value")) or normalize_domain(row.get("target_value"))
                if domain is None:
                    continue
                entity_id = await resolve_domain_entity(an_conn, domain)
                if not entity_id:
                    orphaned += 1
                    continue
                signal_type = "domain_lead"
                base_conf = 0.3
                value = domain
            else:
                mapping = _TYPE_MAP.get(obs_type)
                if not mapping:
                    continue
                signal_type, base_conf = mapping
                scope_platform, scope_puid = _scope_identity(row)
                entity_id, resolution = await _resolve_scoped(
                    an_conn, str(row["target_value"]), scope_platform, scope_puid
                )
                if resolution == "ambiguous":
                    ambiguous += 1
                elif resolution == "platform_id":
                    resolved_by_platform_id += 1
                elif resolution == "username":
                    resolved_by_username += 1
                if not entity_id:
                    orphaned += 1
                    continue
                value = _extract_value(obs_type, str(row.get("value") or ""))
                if not value:
                    continue
            if obs_id in already_bridged_ids or obs_id in inserted_this_batch:
                already += 1
                continue
            per_type[signal_type] = per_type.get(signal_type, 0) + 1
            if len(samples) < 8:
                samples.append(
                    {
                        "target": row["target_value"],
                        "obs_type": obs_type,
                        "signal_type": signal_type,
                        "value": value[:80],
                        "entity_id": entity_id,
                    }
                )
            if dry_run:
                inserted_this_batch.add(obs_id)
                continue
            obs_conf = float(row.get("confidence") or 0.0)
            confidence = max(min(base_conf, obs_conf) if obs_conf > 0 else base_conf, 0.0)
            metadata = {
                "recon_module": module,
                "recon_observation_type": obs_type,
                "recon_target_value": row["target_value"],
                "recon_target_type": row["target_type"],
                "bridge": "recon_bridge.v1",
                "resolution_method": resolution,
            }
            if target_type != "domain":
                scope_platform, scope_puid = _scope_identity(row)
                if scope_platform:
                    metadata["recon_scope_platform"] = scope_platform
                if scope_puid:
                    metadata["recon_scope_platform_user_id"] = scope_puid
            try:
                await _insert_signal(
                    an_conn,
                    entity_id=entity_id,
                    signal_type=signal_type,
                    value=value,
                    confidence=confidence,
                    obs_id=obs_id,
                    metadata=metadata,
                )
                inserted += 1
                inserted_this_batch.add(obs_id)
            except Exception as exc:  # noqa: BLE001
                insert_failures += 1
                logger.warning(
                    "recon_bridge insert failed for obs=%s target=%s: %s",
                    obs_id, row["target_value"], exc,
                )

        if not dry_run and rows and insert_failures == 0:
            cursor = _row_cursor(rows[-1])
            if not explicit_since:
                await _store_cursor(an_conn, cursor)

    logger.info(
        "recon_bridge tick: rows=%d platform_id=%d username=%d ambiguous=%d orphaned=%d inserted=%d already=%d",
        len(rows), resolved_by_platform_id, resolved_by_username,
        ambiguous, orphaned, inserted, already,
    )
    return {
        "dry_run": dry_run,
        "input_rows": len(rows),
        "candidates": sum(per_type.values()) + already,
        "inserted": inserted,
        "already_bridged": already,
        "resolved_by_platform_id": resolved_by_platform_id,
        "resolved_by_username": resolved_by_username,
        "ambiguous_no_entity": ambiguous,
        "orphaned_no_entity": orphaned,
        "skipped_echo_modules": skipped_echo,
        "insert_failures": insert_failures,
        "cursor": _cursor_payload(cursor),
        "by_signal_type": per_type,
        "samples": samples,
    }


async def _cli(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    await init_pools(apply_schema_ddl=False)
    try:
        summary = await bridge_recon_observations(
            dry_run=args.dry_run,
            limit=args.limit,
            since_first_seen_at=args.since_first_seen_at,
            since_observation_id=args.since_observation_id,
        )
    finally:
        await close_pools()
    print(json.dumps(summary, indent=2, sort_keys=True, default=str), flush=True)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Bridge collector recon_observations -> analyzer identity_signals. "
            "Opt-in, manually operated. See module docstring for scope."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be bridged without writing (default: write).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=500,
        help="Max observations to scan per run (default: 500). Bounded on purpose.",
    )
    parser.add_argument(
        "--since-first-seen-at",
        type=str,
        default=None,
        help="Keyset timestamp; requires --since-observation-id and does not update saved state.",
    )
    parser.add_argument(
        "--since-observation-id",
        type=str,
        default=None,
        help="Keyset UUID; requires --since-first-seen-at and does not update saved state.",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(_cli(args)))


if __name__ == "__main__":
    main()
