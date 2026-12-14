import json
import asyncio
import os
import logging
import time
from datetime import datetime, timedelta, timezone

from src.db.connection import get_analyzer_pool, get_collector_pool
from src.pipeline.source_runs import record_source_run, self_rss_mb

logger = logging.getLogger(__name__)

BATCH_SIZE = 5000
SOURCE_QUERY_TIMEOUT_SECONDS = 1800
# Wall-clock budget per source in one build. A full rescan of every source
# exceeded the phase timeout, and the cancellation landed on telegram/REPLIED
# every run, so every source after it (whatsapp, tiktok, youtube, lemon8,
# threads, facebook, website, x) went unbuilt from late Sept to 2026-12-06.
# Keyset pages run newest-first, so a truncated source still has its newest
# rows written; the next source then gets its turn. 0 disables.
SOURCE_BUDGET_SECONDS = int(os.getenv("TIMELINE_SOURCE_BUDGET_SECONDS", "300"))

# Bogus-timestamp floor. Source records occasionally carry epoch-0 (1970) or
# clock-error dates (e.g. GitHub commits with a misconfigured author clock dated
# 1985). Git itself dates to 2005, and this dataset has no legitimate pre-2005
# activity, so events before this are dropped rather than persisted — otherwise
# they land as permanent 1970/198x noise in the timeline (and its partition
# default). Deterministic, so it never removes a legit event.
TIMELINE_MIN_DATE = datetime(2005, 1, 1, tzinfo=timezone.utc)
# Future ceiling: an event can't legitimately be more than a small clock-skew
# margin into the future. Records dated months ahead have appeared from bad
# source clocks and make the data-quality ledger treat a source as clock-skewed.
TIMELINE_MAX_FUTURE = timedelta(days=1)


def _valid_timeline_time(occurred_at: datetime | None, *, now: datetime | None = None) -> bool:
    if occurred_at is None:
        return False
    if not occurred_at.tzinfo:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return TIMELINE_MIN_DATE <= occurred_at <= now + TIMELINE_MAX_FUTURE

PLATFORM_QUERIES = [
    {
        "source": "github",
        "event_type": "CODE_COMMIT",
        "query": """
            SELECT c.sha AS record_id, c.date AS occurred_at,
                   LEFT(c.message, 200) AS title, c.author_login AS entity_ref
            FROM github_commits c
            WHERE c.date IS NOT NULL {where_clause}
            ORDER BY c.date DESC
        """,
        "time_col": "c.date",
    },
    {
        "source": "strava",
        "event_type": "PHYSICAL_ACTIVITY",
        "query": """
            SELECT a.platform_activity_id::text AS record_id, a.start_date AS occurred_at,
                   a.name AS title, ath.username AS entity_ref
            FROM strava_activities a
            LEFT JOIN strava_athletes ath ON a.athlete_id = ath.id
            WHERE a.start_date IS NOT NULL {where_clause}
            ORDER BY a.start_date DESC
        """,
        "time_col": "a.start_date",
    },
    {
        "source": "strava",
        "event_type": "segment_effort",
        "query": """
            SELECT e.platform_effort_id::text AS record_id,
                   (a.start_date + make_interval(secs => COALESCE(e.start_index, 0))) AS occurred_at,
                   LEFT(COALESCE(s.name, e.segment_name, 'Strava segment effort'), 200) AS title,
                   e.platform_athlete_id::text AS entity_ref,
                   ath.username AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'platform_segment_id', e.platform_segment_id,
                       'platform_activity_id', e.platform_activity_id,
                       'segment_name', COALESCE(s.name, e.segment_name),
                       'elapsed_time_s', e.elapsed_time_s,
                       'distance_m', e.distance_m,
                       'start_latlng', s.start_latlng,
                       'end_latlng', s.end_latlng
                   )) AS metadata
            FROM strava_segment_efforts e
            JOIN strava_activities a ON a.platform_activity_id = e.platform_activity_id
            LEFT JOIN strava_segments s ON s.platform_segment_id = e.platform_segment_id
            LEFT JOIN strava_athletes ath ON ath.platform_athlete_id = e.platform_athlete_id
            WHERE a.start_date IS NOT NULL {where_clause}
            ORDER BY a.start_date DESC
        """,
        "time_col": "a.start_date",
    },
    {
        "source": "instagram",
        "event_type": "CONTENT_PUBLISHED",
        "query": """
            SELECT p.platform_post_id AS record_id, p.platform_created_at AS occurred_at,
                   LEFT(p.caption, 200) AS title,
                   pr.platform_user_id::text AS entity_ref, pr.username AS entity_ref2,
                   CASE
                       WHEN p.location_lat IS NOT NULL
                         OR p.location_lng IS NOT NULL
                         OR p.location_name IS NOT NULL
                       THEN jsonb_strip_nulls(jsonb_build_object(
                           'location_lat', p.location_lat,
                           'location_lng', p.location_lng,
                           'location_name', p.location_name
                       ))
                       ELSE '{{}}'::jsonb
                   END AS metadata
            FROM instagram_posts p
            LEFT JOIN instagram_profiles pr ON p.profile_id = pr.id
            WHERE p.platform_created_at IS NOT NULL {where_clause}
            ORDER BY p.platform_created_at DESC
        """,
        "time_col": "p.platform_created_at",
    },
    {
        "source": "telegram",
        "event_type": "REACTION_GIVEN",
        "query": """
            SELECT r.id::text AS record_id, r.added_at AS occurred_at,
                   LEFT(COALESCE(m.text, m.caption, ''), 200) AS title,
                   actor.platform_user_id AS entity_ref, actor.username AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'emoji', r.emoji,
                       'target_message_id', m.platform_message_id,
                       'target_platform_user_id', target.platform_user_id,
                       'target_username', target.username,
                       'target_preview', LEFT(COALESCE(m.text, m.caption, ''), 200)
                   )) AS metadata
            FROM telegram_reactions r
            LEFT JOIN telegram_users actor ON actor.id = r.user_id
            LEFT JOIN telegram_messages m ON m.id = r.message_id
            LEFT JOIN telegram_users target ON target.id = m.sender_id
            WHERE r.added_at IS NOT NULL {where_clause}
            ORDER BY r.added_at DESC
        """,
        "time_col": "r.added_at",
    },
    {
        "source": "telegram",
        "event_type": "REPLIED",
        "query": """
            SELECT m.platform_message_id AS record_id, m.platform_created_at AS occurred_at,
                   LEFT(COALESCE(m.text, m.caption, ''), 200) AS title,
                   actor.platform_user_id AS entity_ref, actor.username AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'reply_to_message_id', m.reply_to_message_id,
                       'target_platform_user_id', target.platform_user_id,
                       'target_username', target.username,
                       'target_preview', LEFT(COALESCE(parent.text, parent.caption, ''), 200)
                   )) AS metadata
            FROM telegram_messages m
            LEFT JOIN telegram_users actor ON actor.id = m.sender_id
            LEFT JOIN telegram_chats chat ON chat.id = m.chat_id
            LEFT JOIN telegram_messages parent
              ON parent.platform_message_id = chat.platform_chat_id || ':' || m.reply_to_message_id
            LEFT JOIN telegram_users target ON target.id = parent.sender_id
            WHERE m.reply_to_message_id IS NOT NULL
              AND m.platform_created_at IS NOT NULL {where_clause}
            ORDER BY m.platform_created_at DESC NULLS LAST
        """,
        "time_col": "m.platform_created_at",
    },
    {
        "source": "telegram",
        "event_type": "MESSAGE_SENT",
        # entity_ref = platform_user_id (matches entity_platform_links.platform_id,
        # the stable numeric Telegram id) with username as fallback. Previously
        # this matched on username ALONE, which is NULL for most senders — only
        # ~1.2% of 1.28M telegram events were attributed. (2026-07-10 attribution fix)
        "query": """
            SELECT m.platform_message_id AS record_id, m.platform_created_at AS occurred_at,
                   LEFT(m.text, 200) AS title,
                   u.platform_user_id AS entity_ref, u.username AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'platform_message_id', m.platform_message_id,
                       'chat_id', m.chat_id::text
                   )) AS metadata
            FROM telegram_messages m
            LEFT JOIN telegram_users u ON m.sender_id = u.id
            WHERE m.platform_created_at IS NOT NULL {where_clause}
            ORDER BY m.platform_created_at DESC NULLS LAST
        """,
        "time_col": "m.platform_created_at",
    },
    {
        "source": "telegram",
        "event_type": "FORWARDED_MESSAGE",
        "query": """
            SELECT m.platform_message_id AS record_id, m.platform_created_at AS occurred_at,
                   LEFT(COALESCE(m.text, m.caption, ''), 200) AS title,
                   actor.platform_user_id AS entity_ref, actor.username AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'forward_from_chat_id', m.forward_from_chat_id,
                       'forward_from_message_id', m.forward_from_message_id,
                       'message_preview', LEFT(COALESCE(m.text, m.caption, ''), 200)
                   )) AS metadata
            FROM telegram_messages m
            LEFT JOIN telegram_users actor ON actor.id = m.sender_id
            WHERE (m.forward_from_chat_id IS NOT NULL OR m.forward_from_message_id IS NOT NULL)
              AND m.platform_created_at IS NOT NULL {where_clause}
            ORDER BY m.platform_created_at DESC NULLS LAST
        """,
        "time_col": "m.platform_created_at",
    },
    {
        "source": "whatsapp",
        "event_type": "MESSAGE_SENT",
        # entity_ref = reconstructed JID (phone_number || '@s.whatsapp.net'), which
        # is what entity_platform_links.platform_id stores for WhatsApp; bare
        # phone_number is the fallback. Previously matched on u.name (display name),
        # which never matches a JID key — 0% of 50.7k whatsapp events were
        # attributed despite 637 whatsapp entities. (2026-07-10 attribution fix)
        # @lid senders (group messages) have NULL phone_number -> the old
        # phone||'@s.whatsapp.net' produced NULL and never attributed (~78% of wa
        # msgs). Resolve @lid -> full phone JID via whatsapp_lid_map (lid=u.platform_user_id,
        # phone_jid is already a full JID). COALESCE to the phone fallback. (SYNC #32)
        "query": """
            SELECT m.platform_message_id AS record_id, m.timestamp AS occurred_at,
                   LEFT(m.text, 200) AS title,
                   COALESCE(lm.phone_jid, u.phone_number || '@s.whatsapp.net') AS entity_ref,
                   COALESCE(split_part(lm.phone_jid, '@', 1), u.phone_number) AS entity_ref2
            FROM whatsapp_messages m
            LEFT JOIN whatsapp_users u ON m.sender_id = u.id
            LEFT JOIN whatsapp_lid_map lm ON lm.lid = u.platform_user_id
            WHERE m.timestamp IS NOT NULL {where_clause}
            ORDER BY m.timestamp DESC
        """,
        "time_col": "m.timestamp",
    },
    {
        "source": "tiktok",
        "event_type": "CONTENT_PUBLISHED",
        "query": """
            SELECT p.platform_post_id AS record_id, p.create_time AS occurred_at,
                   LEFT(p.title, 200) AS title, pr.username AS entity_ref
            FROM tiktok_posts p
            LEFT JOIN tiktok_profiles pr ON p.profile_id = pr.id
            WHERE p.create_time IS NOT NULL {where_clause}
            ORDER BY p.create_time DESC
        """,
        "time_col": "p.create_time",
    },
    {
        "source": "youtube",
        "event_type": "VIDEO_PUBLISHED",
        # entity_ref = platform_channel_id (the UC... id in
        # entity_platform_links.platform_id) with custom_url (@handle) fallback.
        # Previously matched on ch.title (display name) — 0% of 22.4k youtube
        # events were attributed despite 491 youtube entities. (2026-07-10 fix)
        "query": """
            SELECT v.platform_video_id AS record_id, v.platform_published_at AS occurred_at,
                   v.title AS title,
                   ch.platform_channel_id AS entity_ref, ch.custom_url AS entity_ref2
            FROM youtube_videos v
            LEFT JOIN youtube_channels ch ON v.channel_id = ch.id
            WHERE v.platform_published_at IS NOT NULL {where_clause}
            ORDER BY v.platform_published_at DESC
        """,
        "time_col": "v.platform_published_at",
    },
    {
        "source": "lemon8",
        "event_type": "CONTENT_PUBLISHED",
        "query": """
            SELECT p.platform_post_id AS record_id,
                   COALESCE(p.platform_created_at, p.collected_at) AS occurred_at,
                   LEFT(p.title, 200) AS title, pr.username AS entity_ref
            FROM lemon8_posts p
            LEFT JOIN lemon8_profiles pr ON p.profile_id = pr.id
            WHERE COALESCE(p.platform_created_at, p.collected_at) IS NOT NULL {where_clause}
            ORDER BY COALESCE(p.platform_created_at, p.collected_at) DESC
        """,
        "time_col": "COALESCE(p.platform_created_at, p.collected_at)",
    },
    {
        "source": "threads",
        "event_type": "CONTENT_PUBLISHED",
        # entity_ref = author_username; entity_platform_links.platform_id for
        # threads/x is the handle (threads=IG handle). SYNC #34 — entity links
        # for these were added by SYNC #30; this attributes their posts.
        "query": """
            SELECT p.platform_post_id AS record_id,
                   COALESCE(p.platform_created_at, p.collected_at) AS occurred_at,
                   LEFT(p.caption, 200) AS title, p.author_username AS entity_ref
            FROM threads_posts p
            WHERE COALESCE(p.platform_created_at, p.collected_at) IS NOT NULL {where_clause}
            ORDER BY COALESCE(p.platform_created_at, p.collected_at) DESC
        """,
        "time_col": "COALESCE(p.platform_created_at, p.collected_at)",
    },
    {
        "source": "facebook",
        "event_type": "CONTENT_PUBLISHED",
        "query": """
            SELECT p.platform_post_id AS record_id,
                   COALESCE(p.platform_created_at, p.collected_at) AS occurred_at,
                   LEFT(p.caption, 200) AS title,
                   pr.platform_user_id::text AS entity_ref,
                   COALESCE(pr.username, p.author_username) AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'author_username', p.author_username,
                       'media_type', p.media_type,
                       'likes_count', p.likes_count,
                       'comments_count', p.comments_count,
                       'shares_count', p.shares_count
                   )) AS metadata
            FROM facebook_posts p
            LEFT JOIN facebook_profiles pr ON lower(pr.username) = lower(p.author_username)
            WHERE COALESCE(p.platform_created_at, p.collected_at) IS NOT NULL {where_clause}
            ORDER BY COALESCE(p.platform_created_at, p.collected_at) DESC
        """,
        "time_col": "COALESCE(p.platform_created_at, p.collected_at)",
    },
    {
        "source": "website",
        "event_type": "CONTENT_PUBLISHED",
        "query": """
            SELECT p.url_hash AS record_id,
                   p.collected_at AS occurred_at,
                   LEFT(COALESCE(p.title, p.url), 200) AS title,
                   NULL AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object('url', p.url, 'status_code', p.status_code)) AS metadata
            FROM website_pages p
            WHERE p.collected_at IS NOT NULL {where_clause}
            ORDER BY p.collected_at DESC
        """,
        "time_col": "p.collected_at",
    },
    {
        "source": "x",
        "event_type": "CONTENT_PUBLISHED",
        "query": """
            SELECT p.platform_post_id AS record_id,
                   COALESCE(p.platform_created_at, p.collected_at) AS occurred_at,
                   LEFT(p.caption, 200) AS title, p.author_username AS entity_ref
            FROM x_posts p
            WHERE COALESCE(p.platform_created_at, p.collected_at) IS NOT NULL {where_clause}
            ORDER BY COALESCE(p.platform_created_at, p.collected_at) DESC
        """,
        "time_col": "COALESCE(p.platform_created_at, p.collected_at)",
    },
    {
        "source": "github",
        "event_type": "ISSUE_OPENED",
        "query": """
            SELECT i.platform_issue_id::text AS record_id, i.created_at AS occurred_at,
                   i.title AS title, NULL AS entity_ref
            FROM github_issues i
            WHERE i.created_at IS NOT NULL {where_clause}
            ORDER BY i.created_at DESC
        """,
        "time_col": "i.created_at",
    },
    {
        "source": "instagram",
        "event_type": "COMMENT_POSTED",
        "query": """
            SELECT c.platform_comment_id AS record_id, c.platform_created_at AS occurred_at,
                   LEFT(c.text, 200) AS title,
                   c.author_platform_id AS entity_ref, c.author_username AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'post_id', p.platform_post_id,
                       'owner_platform_user_id', pr.platform_user_id,
                       'owner_username', pr.username,
                       'parent_comment_id', c.parent_comment_id,
                       'is_reply', c.is_reply
                   )) AS metadata
            FROM instagram_comments c
            LEFT JOIN instagram_posts p ON p.id = c.post_id
            LEFT JOIN instagram_profiles pr ON pr.id = p.profile_id
            WHERE c.platform_created_at IS NOT NULL {where_clause}
            ORDER BY c.platform_created_at DESC
        """,
        "time_col": "c.platform_created_at",
    },
    {
        "source": "tiktok",
        "event_type": "COMMENT_POSTED",
        "query": """
            SELECT c.platform_comment_id AS record_id, c.platform_created_at AS occurred_at,
                   LEFT(c.text, 200) AS title,
                   c.author_username AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object(
                       'post_id', p.platform_post_id,
                       'owner_platform_user_id', pr.platform_user_id,
                       'owner_username', pr.username,
                       'parent_comment_id', c.parent_comment_id,
                       'reply_count', c.reply_count
                   )) AS metadata
            FROM tiktok_comments c
            LEFT JOIN tiktok_posts p ON p.id = c.post_id
            LEFT JOIN tiktok_profiles pr ON pr.id = p.profile_id
            WHERE c.platform_created_at IS NOT NULL {where_clause}
            ORDER BY c.platform_created_at DESC
        """,
        "time_col": "c.platform_created_at",
    },
    {
        "source": "youtube",
        "event_type": "COMMENT_POSTED",
        "query": """
            SELECT c.platform_comment_id AS record_id, c.platform_published_at AS occurred_at,
                   LEFT(c.text_original, 200) AS title,
                   c.author_channel_id AS entity_ref, c.author_name AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'video_id', v.platform_video_id,
                       'owner_platform_channel_id', ch.platform_channel_id,
                       'owner_handle', ch.custom_url,
                       'parent_comment_id', c.parent_comment_id,
                       'is_reply', c.is_reply
                   )) AS metadata
            FROM youtube_comments c
            LEFT JOIN youtube_videos v ON v.id = c.video_id
            LEFT JOIN youtube_channels ch ON ch.id = v.channel_id
            WHERE c.platform_published_at IS NOT NULL {where_clause}
            ORDER BY c.platform_published_at DESC
        """,
        "time_col": "c.platform_published_at",
    },
    {
        "source": "strava",
        "event_type": "COMMENT_POSTED",
        "query": """
            SELECT c.id::text AS record_id, c.platform_created_at AT TIME ZONE 'UTC' AS occurred_at,
                   LEFT(c.comment_text, 200) AS title,
                   c.platform_athlete_id::text AS entity_ref, c.athlete_name AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'activity_id', a.platform_activity_id,
                       'owner_platform_athlete_id', owner.platform_athlete_id,
                       'owner_username', owner.username
                   )) AS metadata
            FROM strava_activity_comments c
            LEFT JOIN strava_activities a ON a.platform_activity_id = c.platform_activity_id
            LEFT JOIN strava_athletes owner ON owner.id = a.athlete_id
            WHERE c.platform_created_at IS NOT NULL {where_clause}
            ORDER BY c.platform_created_at DESC
        """,
        "time_col": "c.platform_created_at",
    },
    {
        "source": "instagram",
        "event_type": "FOLLOWED",
        "query": """
            SELECT CONCAT_WS(':', f.platform, f.owner_account, f.target_uid, f.direction) AS record_id,
                   COALESCE(f.first_seen, f.last_seen) AS occurred_at,
                   COALESCE(f.target_username, f.target_uid) AS title,
                   f.owner_account AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object(
                       'target_uid', f.target_uid,
                       'target_username', f.target_username,
                       'direction', f.direction,
                       'first_seen', f.first_seen,
                       'last_seen', f.last_seen
                   )) AS metadata
            FROM follow_edges f
            WHERE f.platform = 'instagram'
              AND f.direction = 'following'
              AND COALESCE(f.first_seen, f.last_seen) IS NOT NULL {where_clause}
            ORDER BY COALESCE(f.first_seen, f.last_seen) DESC
        """,
        "time_col": "COALESCE(f.first_seen, f.last_seen)",
    },
    {
        "source": "instagram",
        "event_type": "STORY_POSTED",
        "query": """
            SELECT m.id::text AS record_id,
                   COALESCE(
                       CASE
                           WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$'
                           THEN to_timestamp((m.metadata->>'taken_at')::double precision)
                       END,
                       m.created_at,
                       m.collected_at
                   ) AS occurred_at,
                   LEFT(COALESCE(NULLIF(m.metadata->>'caption', ''), m.entity_name, m.content_id), 200) AS title,
                   m.entity_id AS entity_ref, m.entity_name AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'kind', m.kind,
                       'content_id', m.content_id,
                       'likes_count', NULLIF(m.metadata->>'likes_count', ''),
                       'comments_count', NULLIF(m.metadata->>'comments_count', ''),
                       'views_count', NULLIF(m.metadata->>'views_count', ''),
                       'caption', NULLIF(m.metadata->>'caption', ''),
                       'source_url', m.source_url,
                       'timestamp_source', CASE
                           WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$' THEN 'metadata.taken_at'
                           WHEN m.created_at IS NOT NULL THEN 'created_at'
                           ELSE 'collected_at'
                       END
                   )) AS metadata
            FROM media_items m
            WHERE m.source = 'instagram'
              AND m.kind = 'story'
              AND COALESCE(
                    CASE
                        WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$'
                        THEN to_timestamp((m.metadata->>'taken_at')::double precision)
                    END,
                    m.created_at,
                    m.collected_at
                  ) IS NOT NULL {where_clause}
            ORDER BY occurred_at DESC
        """,
        "time_col": """
            COALESCE(
                CASE
                    WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$'
                    THEN to_timestamp((m.metadata->>'taken_at')::double precision)
                END,
                m.created_at,
                m.collected_at
            )
        """,
    },
    {
        "source": "instagram",
        "event_type": "HIGHLIGHT_POSTED",
        "query": """
            SELECT m.id::text AS record_id,
                   COALESCE(
                       CASE
                           WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$'
                           THEN to_timestamp((m.metadata->>'taken_at')::double precision)
                       END,
                       m.created_at,
                       m.collected_at
                   ) AS occurred_at,
                   LEFT(COALESCE(NULLIF(m.metadata->>'caption', ''), m.entity_name, m.content_id), 200) AS title,
                   m.entity_id AS entity_ref, m.entity_name AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'kind', m.kind,
                       'content_id', m.content_id,
                       'likes_count', NULLIF(m.metadata->>'likes_count', ''),
                       'comments_count', NULLIF(m.metadata->>'comments_count', ''),
                       'views_count', NULLIF(m.metadata->>'views_count', ''),
                       'caption', NULLIF(m.metadata->>'caption', ''),
                       'source_url', m.source_url,
                       'timestamp_source', CASE
                           WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$' THEN 'metadata.taken_at'
                           WHEN m.created_at IS NOT NULL THEN 'created_at'
                           ELSE 'collected_at'
                       END
                   )) AS metadata
            FROM media_items m
            WHERE m.source = 'instagram'
              AND m.kind = 'highlight'
              AND COALESCE(
                    CASE
                        WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$'
                        THEN to_timestamp((m.metadata->>'taken_at')::double precision)
                    END,
                    m.created_at,
                    m.collected_at
                  ) IS NOT NULL {where_clause}
            ORDER BY occurred_at DESC
        """,
        "time_col": """
            COALESCE(
                CASE
                    WHEN COALESCE(m.metadata->>'taken_at', '') ~ '^[0-9]+(\\.[0-9]+)?$'
                    THEN to_timestamp((m.metadata->>'taken_at')::double precision)
                END,
                m.created_at,
                m.collected_at
            )
        """,
    },
    {
        "source": "instagram",
        "event_type": "TAGGED_IN",
        "query": """
            SELECT m.id::text AS record_id,
                   COALESCE(m.created_at, m.collected_at) AS occurred_at,
                   LEFT(COALESCE(m.entity_name, 'Tagged photo'), 200) AS title,
                   m.entity_name AS entity_ref,
                   m.entity_id AS entity_ref2,
                   jsonb_strip_nulls(jsonb_build_object(
                       'content_id', m.content_id,
                       'media_id', NULLIF(split_part(m.content_id, '_', 2), ''),
                       'owner_platform_user_id', NULLIF(split_part(m.content_id, '_', 3), ''),
                       'owner_username', su.username,
                       'source_url', m.source_url,
                       'likes_count', NULLIF(m.metadata->>'likes_count', ''),
                       'comments_count', NULLIF(m.metadata->>'comments_count', ''),
                       'views_count', NULLIF(m.metadata->>'views_count', '')
                   )) AS metadata
            FROM media_items m
            LEFT JOIN social_users su
              ON su.platform = 'instagram'
             AND su.platform_user_id = NULLIF(split_part(m.content_id, '_', 3), '')
            WHERE m.source = 'instagram'
              AND m.kind = 'tagged'
              AND m.entity_name IS NOT NULL
              AND m.entity_name <> ''
              AND COALESCE(m.created_at, m.collected_at) IS NOT NULL {where_clause}
            ORDER BY COALESCE(m.created_at, m.collected_at) DESC
        """,
        "time_col": "COALESCE(m.created_at, m.collected_at)",
    },
    {
        "source": "facetracker",
        "event_type": "PHOTO_COAPPEARANCE",
        "db": "analyzer",
        "entity_ids_direct": True,
        "query": """
            WITH pairs AS (
                SELECT fa.entity_id::text AS owner_entity_id,
                       ef.entity_id::text AS associated_entity_id,
                       fa.media_item_id AS media_item_id,
                       MIN(fa.first_seen_at) AS occurred_at,
                       MIN(fa.source_platform) AS source_platform,
                       MAX(COALESCE(ef.confidence, fa.quality_score, 0)) AS confidence,
                       jsonb_agg(DISTINCT fa.associated_face_id) AS associated_face_ids
                FROM face_associations fa
                JOIN public.entity_faces ef
                  ON ef.face_id = fa.associated_face_id
                WHERE ef.entity_id <> fa.entity_id
                GROUP BY fa.entity_id, ef.entity_id, fa.media_item_id
            )
            SELECT CONCAT(owner_entity_id, ':', associated_entity_id, ':', media_item_id, ':owner') AS record_id,
                   occurred_at,
                   'Co-appeared in a photo with another recognized person' AS title,
                   owner_entity_id AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object(
                       'media_item_id', media_item_id,
                       'other_entity_id', associated_entity_id,
                       'source_platform', source_platform,
                       'confidence', confidence,
                       'associated_face_ids', associated_face_ids,
                       'evidence', 'face_association_entity_face'
                   )) AS metadata
            FROM pairs
            WHERE occurred_at IS NOT NULL {pairs_where_clause}
            UNION ALL
            SELECT CONCAT(owner_entity_id, ':', associated_entity_id, ':', media_item_id, ':associated') AS record_id,
                   occurred_at,
                   'Co-appeared in a photo with another recognized person' AS title,
                   associated_entity_id AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object(
                       'media_item_id', media_item_id,
                       'other_entity_id', owner_entity_id,
                       'source_platform', source_platform,
                       'confidence', confidence,
                       'associated_face_ids', associated_face_ids,
                       'evidence', 'face_association_entity_face'
                   )) AS metadata
            FROM pairs
            WHERE occurred_at IS NOT NULL {pairs_where_clause}
            UNION ALL
            SELECT CONCAT(er.id::text, ':a') AS record_id,
                   COALESCE(er.last_seen_at, er.created_at) AS occurred_at,
                   CONCAT('Co-appeared in a photo with ', COALESCE(other_e.canonical_name, er.entity_b_id::text)) AS title,
                   er.entity_a_id::text AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object(
                       'relationship_id', er.id,
                       'other_entity_id', er.entity_b_id,
                       'other_entity_name', other_e.canonical_name,
                       'confidence', er.weight,
                       'why', er.sources->>'why'
                   )) AS metadata
            FROM entity_relationships er
            LEFT JOIN entities other_e ON other_e.id = er.entity_b_id
            WHERE er.relationship_type = 'mutual_social_face'
              AND COALESCE(er.last_seen_at, er.created_at) IS NOT NULL {relationship_where_clause}
            UNION ALL
            SELECT CONCAT(er.id::text, ':b') AS record_id,
                   COALESCE(er.last_seen_at, er.created_at) AS occurred_at,
                   CONCAT('Co-appeared in a photo with ', COALESCE(other_e.canonical_name, er.entity_a_id::text)) AS title,
                   er.entity_b_id::text AS entity_ref,
                   jsonb_strip_nulls(jsonb_build_object(
                       'relationship_id', er.id,
                       'other_entity_id', er.entity_a_id,
                       'other_entity_name', other_e.canonical_name,
                       'confidence', er.weight,
                       'why', er.sources->>'why'
                   )) AS metadata
            FROM entity_relationships er
            LEFT JOIN entities other_e ON other_e.id = er.entity_a_id
            WHERE er.relationship_type = 'mutual_social_face'
              AND COALESCE(er.last_seen_at, er.created_at) IS NOT NULL {relationship_where_clause}
            ORDER BY occurred_at DESC
        """,
        "time_col": "COALESCE(er.last_seen_at, er.created_at)",
        "time_filters": {
            "pairs_where_clause": "occurred_at",
            "relationship_where_clause": "COALESCE(er.last_seen_at, er.created_at)",
        },
    },
]


async def _get_entity_lookup() -> dict[tuple[str, str], str]:
    pool = get_analyzer_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT entity_id::text, source, platform_id, platform_username
            FROM entity_platform_links
        """)
    lookup: dict[tuple[str, str], str] = {}
    for r in rows:
        if r["platform_username"]:
            lookup[(r["source"], r["platform_username"].lower())] = r["entity_id"]
        lookup[(r["source"], r["platform_id"])] = r["entity_id"]
    return lookup


async def ensure_timeline_partitions(months_ahead: int = 6) -> None:
    """P2-5 maintenance: guarantee a monthly partition exists for the current
    month and the next `months_ahead`, so newly-built events never silently fall
    into the DEFAULT partition. No-op when timeline_events isn't partitioned
    (fresh/pre-migration installs). Idempotent and cheap (catalog lookups)."""
    analyzer = get_analyzer_pool()
    async with analyzer.acquire() as conn:
        is_part = await conn.fetchval("""
            SELECT EXISTS (
                SELECT 1 FROM pg_partitioned_table pt
                JOIN pg_class c ON c.oid = pt.partrelid
                WHERE c.relname = 'timeline_events'
            )
        """)
        if not is_part:
            return
        base = datetime.now(timezone.utc)
        for i in range(months_ahead + 1):
            y = base.year + (base.month - 1 + i) // 12
            mo = (base.month - 1 + i) % 12 + 1
            ny, nmo = (y + 1, 1) if mo == 12 else (y, mo + 1)
            name = f"timeline_events_{y:04d}_{mo:02d}"
            if await conn.fetchval("SELECT to_regclass($1)", f"public.{name}") is not None:
                continue
            try:
                await conn.execute(
                    f"CREATE TABLE {name} PARTITION OF timeline_events "
                    f"FOR VALUES FROM ('{y:04d}-{mo:02d}-01') TO ('{ny:04d}-{nmo:02d}-01')"
                )
                await conn.execute(
                    f"CREATE INDEX IF NOT EXISTS {name}_entity_attributed_time_idx "
                    f"ON {name}(entity_id, occurred_at DESC) WHERE entity_id IS NOT NULL"
                )
                logger.info("Created timeline partition %s", name)
            except Exception:
                # e.g. a stray out-of-range row already sits in DEFAULT for this
                # month — non-fatal; the row stays in default, new ones still work.
                logger.debug("Could not create partition %s (non-fatal)", name, exc_info=True)


async def build_timeline(
    since: datetime | None = None,
    skip_sources: set[str] | None = None,
    only_sources: set[str] | None = None,
    only_event_types: set[str] | None = None,
) -> dict:
    """Build/refresh timeline_events from the collector.

    since: only pull collector rows newer than this (incremental). None = full
        rescan, used by full_resolution to RE-ATTRIBUTE events whose entity was
        resolved after the event was first built.
    skip_sources: platform sources to skip entirely this pass. The full-rescan
        re-attribution is O(all collector rows), dominated by github's ~7.3M
        commits — but github attribution is a hard ceiling (~6 tracked github
        entities) so reprocessing it every 12h yields nothing while pinning a
        CPU on a cursor loop for tens of minutes. The full run passes
        {"github"} here; NEW github events are still picked up by the ordinary
        2-hourly incremental (since=last_run, no skip). (2026-07-10 perf fix)
    """
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()
    skip_sources = skip_sources or set()
    only_sources = only_sources or set()
    only_event_types = only_event_types or set()
    # Keep upcoming monthly partitions provisioned before inserting.
    try:
        await ensure_timeline_partitions()
    except Exception:
        logger.debug("ensure_timeline_partitions failed (non-fatal)", exc_info=True)
    entity_lookup = await _get_entity_lookup()

    stats = {
        "total": 0,
        "processed": 0,
        "inserted": 0,
        "attributed": 0,
        "unresolved": 0,
        "skipped_invalid_time": 0,
        "skipped_tables": [],
        "by_source": {},
    }

    async def _record_source(source_name, status, started_at, processed, inserted_before, error=None):
        # SPEC-04: terminal record per source. Recording must never kill the build.
        try:
            async with analyzer.acquire() as _conn:
                await record_source_run(
                    _conn,
                    phase="timeline",
                    source=source_name,
                    status=status,
                    started_at=started_at,
                    duration_ms=int((datetime.now(timezone.utc) - started_at).total_seconds() * 1000),
                    processed=processed,
                    inserted=max(0, stats["inserted"] - inserted_before),
                    rss_mb=self_rss_mb(),
                    error=error,
                )
        except Exception:
            logger.warning("source_run_status write failed for %s", source_name, exc_info=True)

    for pq in PLATFORM_QUERIES:
        _srs_started = datetime.now(timezone.utc)
        _srs_inserted_before = stats["inserted"]
        if pq["source"] in skip_sources:
            stats["skipped_tables"].append(f"{pq['source']}/{pq['event_type']} (skip_sources)")
            await _record_source(
                f"{pq['source']}/{pq['event_type']}", "skipped", _srs_started, 0,
                _srs_inserted_before, error="skip_sources",
            )
            continue
        if only_sources and pq["source"] not in only_sources:
            continue
        if only_event_types and pq["event_type"] not in only_event_types:
            continue
        query, params = _format_platform_query(pq, since)
        source_name = f"{pq['source']}/{pq['event_type']}"

        try:
            pool = analyzer if pq.get("db") == "analyzer" else collector
            use_keyset = pq.get("db") != "analyzer" and not pq.get("time_filters")

            if use_keyset:
                # Keyset pagination: each page acquires and releases its own
                # collector-pool connection.  No transaction spans the analyzer
                # executemany at _insert_batch — eliminates the cross-pool IIT leak.
                batch: list[tuple] = []
                row_count = 0
                attributed_count = 0
                unresolved_count = 0
                invalid_time_count = 0
                last_ts: datetime | None = None  # high-water mark for keyset
                source_started = time.monotonic()

                while True:
                    if (
                        SOURCE_BUDGET_SECONDS > 0
                        and time.monotonic() - source_started > SOURCE_BUDGET_SECONDS
                    ):
                        logger.warning(
                            "Timeline %s: stopped after %ds budget (%d rows this pass); "
                            "newest rows are written, moving to next source",
                            source_name, SOURCE_BUDGET_SECONDS, row_count,
                        )
                        stats.setdefault("budget_truncated", []).append(source_name)
                        break
                    # Build page query: original query + keyset AND + LIMIT
                    base_query, base_params = _format_platform_query(pq, since)
                    # Strip trailing ORDER BY … — we re-add it with the limit
                    page_query = base_query.rstrip()
                    if last_ts is not None:
                        # Add keyset filter after the existing WHERE clause.
                        # The query already ends with ORDER BY …; inject before it.
                        order_idx = page_query.upper().rfind("ORDER BY")
                        if order_idx != -1:
                            before_order = page_query[:order_idx].rstrip()
                            after_order = page_query[order_idx:]
                        else:
                            before_order = page_query
                            after_order = ""
                        ks_param_n = len(base_params) + 1
                        keyset_clause = f"AND {pq['time_col']} < ${ks_param_n}"
                        page_query = f"{before_order} {keyset_clause} {after_order}"
                        page_params = list(base_params) + [
                            last_ts.replace(tzinfo=None) if last_ts.tzinfo else last_ts
                        ]
                    else:
                        page_params = list(base_params)
                    # Append LIMIT
                    limit_n = len(page_params) + 1
                    page_query = f"{page_query} LIMIT ${limit_n}"
                    page_params.append(BATCH_SIZE)

                    # Fetch one page — connection released immediately after
                    async with pool.acquire() as conn:
                        rows = await conn.fetch(
                            page_query, *page_params,
                            timeout=SOURCE_QUERY_TIMEOUT_SECONDS,
                        )

                    if not rows:
                        break  # done with this source

                    for row in rows:
                        entity_id = None
                        if pq.get("entity_ids_direct"):
                            entity_ref = row.get("entity_ref")
                            entity_id = str(entity_ref) if entity_ref else None
                        else:
                            for _ref_col in ("entity_ref", "entity_ref2"):
                                entity_ref = row.get(_ref_col)
                                if not entity_ref:
                                    continue
                                entity_ref = str(entity_ref)
                                entity_id = entity_lookup.get((pq["source"], entity_ref.lower())) \
                                    or entity_lookup.get((pq["source"], entity_ref))
                                if entity_id:
                                    break

                        occurred_at = row["occurred_at"]
                        if occurred_at and not occurred_at.tzinfo:
                            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
                        if not _valid_timeline_time(occurred_at):
                            invalid_time_count += 1
                            continue

                        batch.append((
                            entity_id,
                            pq["source"],
                            pq["event_type"],
                            str(row["record_id"]),
                            occurred_at,
                            row.get("title"),
                            _jsonb_param(row.get("metadata")),
                        ))
                        row_count += 1
                        if entity_id:
                            attributed_count += 1
                        else:
                            unresolved_count += 1

                    # Flush accumulated batch before fetching next page
                    if batch:
                        await _insert_batch(analyzer, batch)
                        stats["inserted"] += len(batch)
                        batch.clear()

                    # Advance keyset cursor to oldest occurred_at on this page
                    last_occurred_at_val = rows[-1]["occurred_at"]
                    if last_occurred_at_val is None:
                        break  # can't paginate further without a timestamp
                    if last_occurred_at_val.tzinfo is None:
                        last_ts = last_occurred_at_val.replace(tzinfo=timezone.utc)
                    else:
                        last_ts = last_occurred_at_val

                    if len(rows) < BATCH_SIZE:
                        break  # last page — no more rows

                stats["total"] += row_count
                stats["processed"] += row_count
                stats["attributed"] += attributed_count
                stats["unresolved"] += unresolved_count
                stats["skipped_invalid_time"] += invalid_time_count
                stats["by_source"][source_name] = {
                    "processed": row_count,
                    "attributed": attributed_count,
                    "unresolved": unresolved_count,
                    "skipped_invalid_time": invalid_time_count,
                }
                await _record_source(
                    source_name,
                    "budget_truncated" if source_name in stats.get("budget_truncated", []) else ("empty" if row_count == 0 else "ok"),
                    _srs_started, row_count, _srs_inserted_before,
                )
                logger.info(
                    "Timeline %s: %d rows processed (%d attributed, %d unresolved) [keyset]",
                    source_name,
                    row_count,
                    attributed_count,
                    unresolved_count,
                )

            else:
                # Cursor path: kept for analyzer-DB entries (facetracker UNION ALL
                # with time_filters) which do not contribute to collector-pool leaks.
                async with pool.acquire() as conn:
                    async with conn.transaction():
                        cursor = conn.cursor(query, *params, timeout=SOURCE_QUERY_TIMEOUT_SECONDS)

                        batch: list[tuple] = []
                        row_count = 0
                        attributed_count = 0
                        unresolved_count = 0
                        invalid_time_count = 0

                        async for row in cursor:
                            # Try the primary entity_ref then an optional fallback
                            # (entity_ref2) — some sources match on an id column but
                            # keep a handle/username as a secondary key (see the
                            # per-source query comments). First ref that resolves wins.
                            entity_id = None
                            if pq.get("entity_ids_direct"):
                                entity_ref = row.get("entity_ref")
                                entity_id = str(entity_ref) if entity_ref else None
                            else:
                                for _ref_col in ("entity_ref", "entity_ref2"):
                                    entity_ref = row.get(_ref_col)
                                    if not entity_ref:
                                        continue
                                    entity_ref = str(entity_ref)
                                    entity_id = entity_lookup.get((pq["source"], entity_ref.lower())) \
                                        or entity_lookup.get((pq["source"], entity_ref))
                                    if entity_id:
                                        break

                            occurred_at = row["occurred_at"]
                            if occurred_at and not occurred_at.tzinfo:
                                occurred_at = occurred_at.replace(tzinfo=timezone.utc)
                            # Skip null/bogus timestamps so they don't regenerate as
                            # 1970/198x (or far-future) timeline noise.
                            if not _valid_timeline_time(occurred_at):
                                invalid_time_count += 1
                                continue

                            batch.append((
                                entity_id,
                                pq["source"],
                                pq["event_type"],
                                str(row["record_id"]),
                                occurred_at,
                                row.get("title"),
                                _jsonb_param(row.get("metadata")),
                            ))
                            row_count += 1
                            if entity_id:
                                attributed_count += 1
                            else:
                                unresolved_count += 1

                            if len(batch) >= BATCH_SIZE:
                                await _insert_batch(analyzer, batch)
                                stats["inserted"] += len(batch)
                                batch.clear()

                        if batch:
                            await _insert_batch(analyzer, batch)
                            stats["inserted"] += len(batch)

                        stats["total"] += row_count
                        stats["processed"] += row_count
                        stats["attributed"] += attributed_count
                        stats["unresolved"] += unresolved_count
                        stats["skipped_invalid_time"] += invalid_time_count
                        stats["by_source"][source_name] = {
                            "processed": row_count,
                            "attributed": attributed_count,
                            "unresolved": unresolved_count,
                            "skipped_invalid_time": invalid_time_count,
                        }
                        logger.info(
                            "Timeline %s: %d rows processed (%d attributed, %d unresolved)",
                            source_name,
                            row_count,
                            attributed_count,
                            unresolved_count,
                        )

            await _record_source(
                source_name,
                "empty" if row_count == 0 else "ok",
                _srs_started, row_count, _srs_inserted_before,
            )
        except (Exception, asyncio.CancelledError) as e:
            logger.warning("Skipping %s: %s", source_name, e)
            stats["skipped_tables"].append(source_name)
            await _record_source(
                source_name, "failed", _srs_started, 0, _srs_inserted_before, error=str(e),
            )
            if isinstance(e, asyncio.CancelledError):
                raise  # propagate shutdown — do not swallow cancellation

    logger.info("Timeline build complete: %s", stats)
    return stats


def _dedupe_batch(batch: list[tuple]) -> list[tuple]:
    """Drop intra-batch duplicates by (source, event_type, source_record_id).

    The legacy 3-col unique constraint still fires even when occurred_at
    differs (so the 4-col ON CONFLICT arbiter never matches), aborting the
    whole source batch — facebook posts joined/propagated with duplicate
    platform_post_ids hit exactly this (4/4 post-wipe runs failed). First
    occurrence wins, matching the old 3-col semantics.
    """
    seen: set[tuple] = set()
    out: list[tuple] = []
    for row in batch:
        key = (row[1], row[2], row[3])
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def _exclude_existing_keys(batch: list[tuple], existing: set[tuple]) -> list[tuple]:
    return [r for r in batch if (r[1], r[2], r[3]) not in existing]


async def _insert_batch(pool, batch: list[tuple]) -> None:
    batch = _dedupe_batch(batch)
    if not batch:
        return
    async with pool.acquire() as conn:
        # Skip rows whose legacy 3-col key already exists with a different
        # occurred_at (e.g. facebook posts whose fallback collected_at moved
        # between runs): the 4-col arbiter cannot match them and the 3-col
        # unique would abort the whole batch. First writer wins.
        groups: dict[tuple, list[str]] = {}
        for r in batch:
            groups.setdefault((r[1], r[2]), []).append(r[3])
        existing: set[tuple] = set()
        for (src, etype), ids in groups.items():
            rows = await conn.fetch(
                """
                SELECT source_record_id FROM timeline_events
                WHERE source = $1 AND event_type = $2 AND source_record_id = ANY($3::text[])
                """,
                src, etype, ids,
            )
            existing.update((src, etype, r["source_record_id"]) for r in rows)
        batch = _exclude_existing_keys(batch, existing)
        if not batch:
            return
        await conn.executemany("""
            INSERT INTO timeline_events
                (entity_id, source, event_type, source_record_id, occurred_at, title, metadata)
            VALUES ($1::uuid, $2, $3, $4, $5, $6, $7::jsonb)
            -- P2-5: 4-col conflict target (includes occurred_at) so the upsert
            -- works on the month-partitioned table, where every unique key must
            -- include the partition column. occurred_at is deterministic per
            -- (source,event_type,source_record_id), so this preserves the old
            -- 3-col semantics. Backed by idx_timeline_uniq4.
            ON CONFLICT (source, event_type, source_record_id, occurred_at)
            DO UPDATE SET
                entity_id = COALESCE(EXCLUDED.entity_id, timeline_events.entity_id),
                title = EXCLUDED.title,
                metadata = EXCLUDED.metadata
            -- Only write when the attribution actually changes. Without this
            -- guard every conflicting row is rewritten on each full rebuild,
            -- churning millions of dead tuples and growing the C:-backed
            -- Postgres volume for no reason. IS DISTINCT FROM handles NULLs on
            -- both sides. Metadata/title updates are also allowed so newly-added
            -- source payloads can backfill existing timeline rows.
            WHERE (
                    EXCLUDED.entity_id IS NOT NULL
                    AND timeline_events.entity_id IS DISTINCT FROM EXCLUDED.entity_id
                  )
               OR timeline_events.title IS DISTINCT FROM EXCLUDED.title
               OR timeline_events.metadata IS DISTINCT FROM EXCLUDED.metadata
        """, batch)


def _jsonb_param(raw) -> str:
    if raw is None:
        return "{}"
    if isinstance(raw, str):
        return raw
    return json.dumps(raw, default=str)


def _format_platform_query(pq: dict, since: datetime | None) -> tuple[str, list]:
    format_args = {"where_clause": ""}
    time_filters = pq.get("time_filters") or {}
    for placeholder in time_filters:
        format_args[placeholder] = ""

    params: list = []
    if since:
        if time_filters:
            for placeholder, time_col in time_filters.items():
                format_args[placeholder] = f"AND {time_col} > $1"
        else:
            format_args["where_clause"] = f"AND {pq['time_col']} > $1"

        if pq.get("db") == "analyzer" or since.tzinfo is None:
            params.append(since)
        else:
            params.append(since.astimezone(timezone.utc).replace(tzinfo=None))

    return pq["query"].format(**format_args), params


async def repair_replied_metadata(batch_size: int = 2000, max_batches: int | None = None) -> dict:
    analyzer = get_analyzer_pool()
    collector = get_collector_pool()
    stats = {"scanned": 0, "updated": 0, "resolved_targets": 0}
    last_occurred_at = None
    last_source_record_id = None
    batches_run = 0

    while True:
        if max_batches is not None and batches_run >= max_batches:
            break
        async with analyzer.acquire() as aconn:
            rows = await aconn.fetch(
                """
                SELECT source_record_id, occurred_at
                FROM timeline_events
                WHERE source = 'telegram'
                  AND event_type = 'REPLIED'
                  AND (
                    $1::timestamptz IS NULL
                    OR (occurred_at, source_record_id) < ($1::timestamptz, $2::text)
                  )
                ORDER BY occurred_at DESC, source_record_id DESC
                LIMIT $3
                """,
                last_occurred_at,
                last_source_record_id,
                batch_size,
                timeout=SOURCE_QUERY_TIMEOUT_SECONDS,
            )
        if not rows:
            break

        batch_ids = [row["source_record_id"] for row in rows]
        updated, resolved = await _repair_replied_batch(batch_ids, collector, analyzer)
        stats["scanned"] += len(batch_ids)
        stats["updated"] += updated
        stats["resolved_targets"] += resolved
        last_occurred_at = rows[-1]["occurred_at"]
        last_source_record_id = rows[-1]["source_record_id"]
        batches_run += 1

    logger.info("Replied metadata repair complete: %s", stats)
    return stats


async def _repair_replied_batch(
    source_ids: list[str],
    collector_pool,
    analyzer_pool,
) -> tuple[int, int]:
    async with collector_pool.acquire() as cconn:
        rows = await cconn.fetch(
            """
            SELECT m.platform_message_id,
                   jsonb_strip_nulls(jsonb_build_object(
                       'reply_to_message_id', m.reply_to_message_id,
                       'target_platform_user_id', target.platform_user_id,
                       'target_username', target.username,
                       'target_preview', LEFT(COALESCE(parent.text, parent.caption, ''), 200),
                       'reply_repair_checked', true,
                       'reply_target_resolved', CASE
                           WHEN target.platform_user_id IS NOT NULL OR target.username IS NOT NULL
                           THEN true
                           ELSE false
                       END
                   )) AS metadata,
                   CASE WHEN target.platform_user_id IS NOT NULL OR target.username IS NOT NULL THEN 1 ELSE 0 END AS resolved
            FROM telegram_messages m
            LEFT JOIN telegram_chats chat ON chat.id = m.chat_id
            LEFT JOIN telegram_messages parent
              ON parent.platform_message_id = chat.platform_chat_id || ':' || m.reply_to_message_id
            LEFT JOIN telegram_users target ON target.id = parent.sender_id
            WHERE m.platform_message_id = ANY($1::text[])
            """,
            source_ids,
            timeout=SOURCE_QUERY_TIMEOUT_SECONDS,
        )
    payloads = [(
        row["platform_message_id"],
        _jsonb_param(row["metadata"]),
    ) for row in rows]
    if not payloads:
        return 0, 0
    resolved = sum(int(row["resolved"] or 0) for row in rows)
    async with analyzer_pool.acquire() as aconn:
        result = await aconn.execute(
            """
            UPDATE timeline_events AS te
            SET metadata = COALESCE(te.metadata, '{}'::jsonb) || payload.metadata
            FROM unnest($1::text[], $2::jsonb[]) AS payload(source_record_id, metadata)
            WHERE te.source = 'telegram'
              AND te.event_type = 'REPLIED'
              AND te.source_record_id = payload.source_record_id
              AND te.metadata IS DISTINCT FROM (COALESCE(te.metadata, '{}'::jsonb) || payload.metadata)
            """,
            [row[0] for row in payloads],
            [row[1] for row in payloads],
            timeout=SOURCE_QUERY_TIMEOUT_SECONDS,
        )
    updated = int(result.split()[-1]) if result.startswith("UPDATE ") else 0
    return updated, resolved
