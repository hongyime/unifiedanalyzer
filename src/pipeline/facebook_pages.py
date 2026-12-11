"""Reversible retraction of analyzer artifacts linked only to Facebook Pages.

Collector `facebook_profiles.is_person=false` rows are Pages, not people.
Only active Facebook links are matched here. A Page-only entity has no
other active, non-Page link. Retraction never deletes entities or messages:
it sets `entity_platform_links.retracted_at` and identity-signal JSON metadata
markers (`retracted_at` + `retraction_reason`), both of which can be removed.
"""
from __future__ import annotations

from typing import Any

from src.db.connection import get_analyzer_pool, get_collector_pool

PAGE_RETRACTION_REASON = "facebook_page_not_person"


def _is_page_link(link: dict[str, Any], page_ids: set[str], page_usernames: set[str]) -> bool:
    if link.get("source") != "facebook":
        return False
    platform_id = str(link.get("platform_id") or "")
    username = str(link.get("platform_username") or "").lower().lstrip("@")
    return platform_id in page_ids or username in page_usernames


def select_page_only_entity_ids(
    links: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    *,
    include_retracted: bool = False,
) -> set[str]:
    page_ids = {str(p["platform_user_id"]) for p in pages if p.get("platform_user_id")}
    page_usernames = {
        str(p["username"]).lower().lstrip("@") for p in pages if p.get("username")
    }
    considered = links if include_retracted else [r for r in links if r.get("retracted_at") is None]
    page_entities = {
        str(r["entity_id"])
        for r in considered
        if _is_page_link(r, page_ids, page_usernames)
    }
    other_entities = {
        str(r["entity_id"])
        for r in links
        if r.get("retracted_at") is None and not _is_page_link(r, page_ids, page_usernames)
    }
    return page_entities - other_entities


async def _apply_retraction(conn, link_ids: list[str], signal_ids: list[str]) -> None:
    if link_ids:
        await conn.execute(
            "UPDATE entity_platform_links SET retracted_at = NOW() WHERE id = ANY($1::uuid[])",
            link_ids,
        )
    if signal_ids:
        await conn.execute(
            """
            UPDATE identity_signals
            SET metadata = COALESCE(metadata, '{}'::jsonb) || jsonb_build_object(
                'retracted_at', NOW()::text,
                'retraction_reason', $2::text
            )
            WHERE id = ANY($1::uuid[])
            """,
            signal_ids,
            PAGE_RETRACTION_REASON,
        )


async def _apply_restoration(conn, link_ids: list[str], signal_ids: list[str]) -> None:
    if link_ids:
        await conn.execute(
            "UPDATE entity_platform_links SET retracted_at = NULL WHERE id = ANY($1::uuid[])",
            link_ids,
        )
    if signal_ids:
        await conn.execute(
            """
            UPDATE identity_signals
            SET metadata = COALESCE(metadata, '{}'::jsonb) - 'retracted_at' - 'retraction_reason'
            WHERE id = ANY($1::uuid[])
              AND metadata->>'retraction_reason' = $2::text
            """,
            signal_ids,
            PAGE_RETRACTION_REASON,
        )


async def _load_pages_and_links() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    async with collector.acquire() as conn:
        pages = [dict(r) for r in await conn.fetch(
            "SELECT platform_user_id, username FROM facebook_profiles WHERE is_person IS FALSE"
        )]
    async with analyzer.acquire() as conn:
        links = [dict(r) for r in await conn.fetch(
            "SELECT id::text AS id, entity_id::text AS entity_id, source, platform_id, platform_username, retracted_at FROM entity_platform_links"
        )]
    return pages, links


def _page_link_ids(links: list[dict[str, Any]], pages: list[dict[str, Any]], entity_ids: set[str], *, retracted: bool) -> list[str]:
    page_ids = {str(p["platform_user_id"]) for p in pages if p.get("platform_user_id")}
    page_usernames = {str(p["username"]).lower().lstrip("@") for p in pages if p.get("username")}
    return [
        str(r["id"])
        for r in links
        if str(r["entity_id"]) in entity_ids
        and _is_page_link(r, page_ids, page_usernames)
        and (r.get("retracted_at") is not None if retracted else r.get("retracted_at") is None)
    ]


async def retract_facebook_page_only(dry_run: bool = True) -> dict[str, int]:
    pages, links = await _load_pages_and_links()
    entity_ids = select_page_only_entity_ids(links, pages, include_retracted=False)
    link_ids = _page_link_ids(links, pages, entity_ids, retracted=False)
    analyzer = get_analyzer_pool()
    signal_ids: list[str] = []
    if entity_ids:
        async with analyzer.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id::text AS id FROM identity_signals
                WHERE entity_id = ANY($1::uuid[])
                  AND COALESCE(metadata->>'retracted_at', '') = ''
                """,
                sorted(entity_ids),
            )
            signal_ids = [str(r["id"]) for r in rows]
    result = {
        "pages_total": len(pages),
        "page_only_entities": len(entity_ids),
        "page_links": len(link_ids),
        "identity_signals": len(signal_ids),
        "dry_run": int(bool(dry_run)),
    }
    if not dry_run and (link_ids or signal_ids):
        async with analyzer.acquire() as conn:
            await _apply_retraction(conn, link_ids, signal_ids)
    return result


async def restore_facebook_page_only(dry_run: bool = True) -> dict[str, int]:
    pages, links = await _load_pages_and_links()
    entity_ids = select_page_only_entity_ids(links, pages, include_retracted=True)
    link_ids = _page_link_ids(links, pages, entity_ids, retracted=True)
    analyzer = get_analyzer_pool()
    signal_ids: list[str] = []
    if entity_ids:
        async with analyzer.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id::text AS id FROM identity_signals
                WHERE entity_id = ANY($1::uuid[])
                  AND metadata->>'retraction_reason' = $2::text
                """,
                sorted(entity_ids),
                PAGE_RETRACTION_REASON,
            )
            signal_ids = [str(r["id"]) for r in rows]
    result = {
        "pages_total": len(pages),
        "page_only_entities": len(entity_ids),
        "page_links": len(link_ids),
        "identity_signals": len(signal_ids),
        "dry_run": int(bool(dry_run)),
    }
    if not dry_run and (link_ids or signal_ids):
        async with analyzer.acquire() as conn:
            await _apply_restoration(conn, link_ids, signal_ids)
    return result
