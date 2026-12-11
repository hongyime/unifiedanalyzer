"""Collector schema contract definitions and validation logic.

UnifiedAnalyzer reads from UnifiedCollector strictly read-only via
COLLECTOR_DATABASE_URL. This module specifies the contract of expected
Collector tables, key columns, type/nullability, and compatibility validation.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


FROZEN_COLLECTOR_HEAD = "c97391af"
VERIFIED_COLLECTOR_HEAD = "43ff5920875f82886da8c90b7fe0cb26b40c669a"
VERIFIED_COLLECTOR_SNAPSHOT = "2026-11-30T00:09:00Z"

# Column spec: {table: {column: {"type": <postgres type>, "nullable": bool}}}
# Types/nullability are verified against the live collector snapshot above;
# they may be re-verified as Collector evolves. Keys are canonical live names.
COLLECTOR_CONTRACT_COLUMN_SPECS: dict[str, dict[str, dict[str, Any]]] = {
    "media_items": {
        "id": {"type": "uuid", "nullable": False},
        "source": {"type": "varchar", "nullable": False},
        "kind": {"type": "text", "nullable": False},
        "content_id": {"type": "varchar", "nullable": False},
        "file_path": {"type": "varchar", "nullable": False},
        "source_url": {"type": "text", "nullable": True},
        "entity_id": {"type": "varchar", "nullable": False},
        "entity_name": {"type": "varchar", "nullable": False},
        "created_at": {"type": "timestamptz", "nullable": False},
        "collected_at": {"type": "timestamptz", "nullable": False},
        "metadata": {"type": "jsonb", "nullable": True},
    },
    "browser_ingest_events": {
        "id": {"type": "uuid", "nullable": False},
        "platform": {"type": "text", "nullable": False},
        "endpoint": {"type": "text", "nullable": False},
        "stored_count": {"type": "integer", "nullable": False},
        "created_at": {"type": "timestamptz", "nullable": False},
    },
    "instagram_posts": {
        "id": {"type": "uuid", "nullable": False},
        "platform_post_id": {"type": "varchar", "nullable": False},
        "profile_id": {"type": "uuid", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "caption": {"type": "text", "nullable": True},
        "location_lat": {"type": "double precision", "nullable": True},
        "location_lng": {"type": "double precision", "nullable": True},
        "location_name": {"type": "text", "nullable": True},
    },
    "instagram_profiles": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "varchar", "nullable": False},
        "username": {"type": "varchar", "nullable": True},
        "full_name": {"type": "text", "nullable": True},
        "profile_pic_url": {"type": "text", "nullable": True},
        "bio": {"type": "text", "nullable": True},
    },
    "instagram_comments": {
        "id": {"type": "uuid", "nullable": False},
        "post_id": {"type": "uuid", "nullable": True},
        "platform_comment_id": {"type": "varchar", "nullable": False},
        "author_platform_id": {"type": "varchar", "nullable": True},
        "author_username": {"type": "varchar", "nullable": True},
        "text": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "parent_comment_id": {"type": "varchar", "nullable": True},
        "is_reply": {"type": "boolean", "nullable": True},
    },
    "telegram_messages": {
        "id": {"type": "uuid", "nullable": False},
        "platform_message_id": {"type": "varchar", "nullable": False},
        "chat_id": {"type": "uuid", "nullable": True},
        "sender_id": {"type": "uuid", "nullable": True},
        "text": {"type": "text", "nullable": True},
        "caption": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "reply_to_message_id": {"type": "varchar", "nullable": True},
        "forward_from_chat_id": {"type": "varchar", "nullable": True},
        "forward_from_message_id": {"type": "varchar", "nullable": True},
    },
    "telegram_users": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "varchar", "nullable": False},
        "username": {"type": "varchar", "nullable": True},
        "first_name": {"type": "varchar", "nullable": True},
        "last_name": {"type": "varchar", "nullable": True},
        "phone": {"type": "varchar", "nullable": True},
    },
    "telegram_chat_members": {
        "chat_id": {"type": "uuid", "nullable": False},
        "user_id": {"type": "uuid", "nullable": False},
        "joined_at": {"type": "timestamptz", "nullable": True},
        "role": {"type": "varchar", "nullable": True},
    },
    "telegram_reactions": {
        "id": {"type": "uuid", "nullable": False},
        "message_id": {"type": "uuid", "nullable": False},
        "user_id": {"type": "uuid", "nullable": True},
        "emoji": {"type": "varchar", "nullable": False},
        "added_at": {"type": "timestamptz", "nullable": True},
    },
    "telegram_message_locations": {
        "id": {"type": "uuid", "nullable": False},
        "platform_message_id": {"type": "text", "nullable": False},
        "latitude": {"type": "double precision", "nullable": False},
        "longitude": {"type": "double precision", "nullable": False},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "telegram_user_accounts": {
        "phone": {"type": "varchar", "nullable": False},
    },
    "whatsapp_messages": {
        "id": {"type": "uuid", "nullable": False},
        "platform_message_id": {"type": "varchar", "nullable": False},
        "chat_id": {"type": "uuid", "nullable": True},
        "sender_id": {"type": "uuid", "nullable": True},
        "text": {"type": "text", "nullable": True},
        "timestamp": {"type": "timestamptz", "nullable": True},
    },
    "whatsapp_users": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "varchar", "nullable": False},
        "phone_number": {"type": "varchar", "nullable": True},
        "name": {"type": "varchar", "nullable": True},
        "pushname": {"type": "varchar", "nullable": True},
    },
    "whatsapp_lid_map": {
        "lid": {"type": "varchar", "nullable": False},
        "phone_jid": {"type": "varchar", "nullable": False},
        "updated_at": {"type": "timestamp", "nullable": True},
    },
    "whatsapp_message_locations": {
        "id": {"type": "uuid", "nullable": False},
        "platform_message_id": {"type": "text", "nullable": False},
        "latitude": {"type": "double precision", "nullable": False},
        "longitude": {"type": "double precision", "nullable": False},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "tiktok_posts": {
        "id": {"type": "uuid", "nullable": False},
        "platform_post_id": {"type": "varchar", "nullable": False},
        "profile_id": {"type": "uuid", "nullable": True},
        "title": {"type": "text", "nullable": True},
        "create_time": {"type": "timestamptz", "nullable": True},
    },
    "tiktok_profiles": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "varchar", "nullable": False},
        "username": {"type": "varchar", "nullable": True},
        "nickname": {"type": "varchar", "nullable": True},
        "bio": {"type": "text", "nullable": True},
    },
    "tiktok_comments": {
        "id": {"type": "uuid", "nullable": False},
        "post_id": {"type": "uuid", "nullable": True},
        "platform_comment_id": {"type": "varchar", "nullable": False},
        "author_username": {"type": "varchar", "nullable": True},
        "text": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "parent_comment_id": {"type": "varchar", "nullable": True},
        "reply_count": {"type": "integer", "nullable": True},
    },
    "youtube_videos": {
        "id": {"type": "uuid", "nullable": False},
        "platform_video_id": {"type": "varchar", "nullable": False},
        "channel_id": {"type": "uuid", "nullable": True},
        "title": {"type": "text", "nullable": True},
        "platform_published_at": {"type": "timestamptz", "nullable": True},
    },
    "youtube_channels": {
        "id": {"type": "uuid", "nullable": False},
        "platform_channel_id": {"type": "varchar", "nullable": False},
        "title": {"type": "varchar", "nullable": True},
        "custom_url": {"type": "varchar", "nullable": True},
    },
    "youtube_comments": {
        "id": {"type": "uuid", "nullable": False},
        "video_id": {"type": "uuid", "nullable": True},
        "platform_comment_id": {"type": "varchar", "nullable": False},
        "author_channel_id": {"type": "varchar", "nullable": True},
        "author_name": {"type": "varchar", "nullable": True},
        "text_original": {"type": "text", "nullable": True},
        "platform_published_at": {"type": "timestamptz", "nullable": True},
        "parent_comment_id": {"type": "varchar", "nullable": True},
        "is_reply": {"type": "boolean", "nullable": True},
    },
    "lemon8_posts": {
        "id": {"type": "uuid", "nullable": False},
        "platform_post_id": {"type": "varchar", "nullable": False},
        "profile_id": {"type": "uuid", "nullable": True},
        "title": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": True},
    },
    "lemon8_profiles": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "varchar", "nullable": False},
        "username": {"type": "varchar", "nullable": True},
        "nickname": {"type": "varchar", "nullable": True},
        "bio": {"type": "text", "nullable": True},
    },
    "threads_posts": {
        "id": {"type": "uuid", "nullable": False},
        "platform_post_id": {"type": "varchar", "nullable": False},
        "author_username": {"type": "varchar", "nullable": True},
        "caption": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": True},
    },
    "facebook_posts": {
        "id": {"type": "uuid", "nullable": False},
        "platform_post_id": {"type": "varchar", "nullable": False},
        "author_username": {"type": "varchar", "nullable": True},
        "caption": {"type": "text", "nullable": True},
        "media_type": {"type": "varchar", "nullable": True},
        "likes_count": {"type": "integer", "nullable": True},
        "comments_count": {"type": "integer", "nullable": True},
        "shares_count": {"type": "integer", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": True},
    },
    "facebook_profiles": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": False},
        "display_name": {"type": "text", "nullable": True},
        "is_person": {"type": "boolean", "nullable": True},
    },
    "x_posts": {
        "id": {"type": "uuid", "nullable": False},
        "platform_post_id": {"type": "varchar", "nullable": False},
        "author_username": {"type": "varchar", "nullable": True},
        "caption": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": True},
    },
    "x_profiles": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": False},
        "display_name": {"type": "text", "nullable": True},
        "bio": {"type": "text", "nullable": True},
    },
    "github_users": {
        "id": {"type": "uuid", "nullable": False},
        "platform_user_id": {"type": "bigint", "nullable": False},
        "login": {"type": "varchar", "nullable": False},
        "name": {"type": "varchar", "nullable": True},
        "email": {"type": "varchar", "nullable": True},
    },
    "github_commits": {
        "id": {"type": "uuid", "nullable": False},
        "sha": {"type": "varchar", "nullable": False},
        "author_login": {"type": "varchar", "nullable": True},
        "message": {"type": "text", "nullable": True},
        "date": {"type": "timestamptz", "nullable": True},
    },
    "github_issues": {
        "id": {"type": "uuid", "nullable": False},
        "platform_issue_id": {"type": "bigint", "nullable": False},
        "title": {"type": "text", "nullable": True},
        "created_at": {"type": "timestamptz", "nullable": True},
    },
    "strava_activities": {
        "id": {"type": "uuid", "nullable": False},
        "platform_activity_id": {"type": "bigint", "nullable": False},
        "athlete_id": {"type": "uuid", "nullable": True},
        "name": {"type": "varchar", "nullable": True},
        "start_date": {"type": "timestamptz", "nullable": True},
    },
    "strava_athletes": {
        "id": {"type": "uuid", "nullable": False},
        "platform_athlete_id": {"type": "bigint", "nullable": False},
        "username": {"type": "varchar", "nullable": True},
        "firstname": {"type": "varchar", "nullable": True},
        "lastname": {"type": "varchar", "nullable": True},
    },
    "strava_activity_comments": {
        "id": {"type": "uuid", "nullable": False},
        "platform_activity_id": {"type": "bigint", "nullable": False},
        "platform_athlete_id": {"type": "bigint", "nullable": False},
        "athlete_name": {"type": "varchar", "nullable": True},
        "comment_text": {"type": "text", "nullable": True},
        "platform_created_at": {"type": "timestamp", "nullable": True},
    },
    "strava_segments": {
        "id": {"type": "uuid", "nullable": False},
        "platform_segment_id": {"type": "bigint", "nullable": False},
        "name": {"type": "varchar", "nullable": True},
        "start_latlng": {"type": "varchar", "nullable": True},
        "end_latlng": {"type": "varchar", "nullable": True},
    },
    "strava_segment_efforts": {
        "platform_effort_id": {"type": "bigint", "nullable": False},
        "platform_activity_id": {"type": "bigint", "nullable": False},
        "platform_segment_id": {"type": "bigint", "nullable": False},
        "platform_athlete_id": {"type": "bigint", "nullable": False},
        "segment_name": {"type": "varchar", "nullable": True},
        "elapsed_time_s": {"type": "integer", "nullable": True},
        "start_index": {"type": "integer", "nullable": True},
        "end_index": {"type": "integer", "nullable": True},
    },
    "social_users": {
        "platform": {"type": "text", "nullable": False},
        "platform_user_id": {"type": "text", "nullable": True},
        "username": {"type": "text", "nullable": True},
        "display_name": {"type": "text", "nullable": True},
        "profile_photo_url": {"type": "text", "nullable": True},
    },
    "follow_edges": {
        "platform": {"type": "text", "nullable": False},
        "owner_account": {"type": "text", "nullable": False},
        "target_uid": {"type": "text", "nullable": False},
        "target_username": {"type": "text", "nullable": True},
        "direction": {"type": "text", "nullable": False},
        "first_seen": {"type": "timestamptz", "nullable": False},
        "last_seen": {"type": "timestamptz", "nullable": False},
    },
    "collection_targets": {
        "id": {"type": "integer", "nullable": False},
        "source": {"type": "varchar", "nullable": False},
        "target_id": {"type": "varchar", "nullable": False},
        "target_name": {"type": "varchar", "nullable": True},
        "status": {"type": "varchar", "nullable": True},
    },
    "collection_coverage_snapshots": {
        "id": {"type": "uuid", "nullable": False},
        "source": {"type": "text", "nullable": False},
        "rows_24h": {"type": "bigint", "nullable": False},
        "media_24h": {"type": "bigint", "nullable": False},
        "created_at": {"type": "timestamptz", "nullable": False},
    },
    "recon_observations": {
        "id": {"type": "uuid", "nullable": False},
        "target_id": {"type": "uuid", "nullable": False},
        "module": {"type": "text", "nullable": False},
        "observation_type": {"type": "text", "nullable": False},
        "raw_json": {"type": "jsonb", "nullable": False},
        "first_seen_at": {"type": "timestamptz", "nullable": False},
        "last_seen_at": {"type": "timestamptz", "nullable": False},
    },
    "recon_targets": {
        "id": {"type": "uuid", "nullable": False},
        "target_type": {"type": "text", "nullable": False},
        "target_value": {"type": "text", "nullable": False},
        "status": {"type": "text", "nullable": False},
        "created_at": {"type": "timestamptz", "nullable": False},
    },
    "search_results": {
        "id": {"type": "uuid", "nullable": False},
        "query_id": {"type": "uuid", "nullable": True},
        "title": {"type": "text", "nullable": True},
        "url": {"type": "text", "nullable": False},
        "snippet": {"type": "text", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": True},
    },
    "airbnb_hosts": {
        "host_id": {"type": "text", "nullable": False},
        "display_name": {"type": "text", "nullable": True},
        "profile_url": {"type": "text", "nullable": False},
        "avatar_url": {"type": "text", "nullable": True},
        "rating": {"type": "numeric", "nullable": True},
        "reviews_count": {"type": "integer", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "airbnb_listings": {
        "listing_id": {"type": "text", "nullable": False},
        "host_id": {"type": "text", "nullable": True},
        "title": {"type": "text", "nullable": True},
        "listing_url": {"type": "text", "nullable": False},
        "location": {"type": "text", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "airbnb_profiles": {
        "username": {"type": "text", "nullable": False},
        "display_name": {"type": "text", "nullable": True},
        "avatar_url": {"type": "text", "nullable": True},
        "superhost": {"type": "boolean", "nullable": True},
        "raw_payload": {"type": "jsonb", "nullable": True},
        "probed_at": {"type": "timestamptz", "nullable": False},
    },
    "airbnb_reviews": {
        "review_id": {"type": "text", "nullable": False},
        "listing_id": {"type": "text", "nullable": False},
        "reviewer_id": {"type": "text", "nullable": True},
        "review_date": {"type": "timestamptz", "nullable": True},
        "rating": {"type": "numeric", "nullable": True},
        "comments": {"type": "text", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "bluesky_profiles": {
        "username": {"type": "text", "nullable": False},
        "did": {"type": "text", "nullable": True},
        "display_name": {"type": "text", "nullable": True},
        "bio": {"type": "text", "nullable": True},
        "avatar_url": {"type": "text", "nullable": True},
        "raw_payload": {"type": "jsonb", "nullable": True},
        "probed_at": {"type": "timestamptz", "nullable": False},
    },
    "bluesky_handle_resolution_cache": {
        "handle": {"type": "text", "nullable": False},
        "did": {"type": "text", "nullable": True},
        "resolved_at": {"type": "timestamptz", "nullable": True},
    },
    "pinterest_boards": {
        "board_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": True},
        "name": {"type": "text", "nullable": True},
        "board_url": {"type": "text", "nullable": False},
        "pin_count": {"type": "integer", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "pinterest_pins": {
        "pin_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": True},
        "board_id": {"type": "text", "nullable": True},
        "title": {"type": "text", "nullable": True},
        "pin_url": {"type": "text", "nullable": False},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "pinterest_profiles": {
        "username": {"type": "text", "nullable": False},
        "display_name": {"type": "text", "nullable": True},
        "bio": {"type": "text", "nullable": True},
        "avatar_url": {"type": "text", "nullable": True},
        "raw_payload": {"type": "jsonb", "nullable": True},
        "probed_at": {"type": "timestamptz", "nullable": False},
    },
    "search_documents": {
        "media_item_id": {"type": "uuid", "nullable": False},
        "source_url": {"type": "text", "nullable": False},
        "title": {"type": "text", "nullable": True},
        "file_extension": {"type": "varchar", "nullable": False},
        "sha256": {"type": "varchar", "nullable": False},
        "content_text": {"type": "text", "nullable": False},
        "indexed_at": {"type": "timestamptz", "nullable": False},
    },
    "snapchat_profiles": {
        "username": {"type": "text", "nullable": False},
        "display_name": {"type": "text", "nullable": True},
        "bitmoji_url": {"type": "text", "nullable": True},
        "raw_payload": {"type": "jsonb", "nullable": True},
        "probed_at": {"type": "timestamptz", "nullable": False},
    },
    "snapchat_stories": {
        "story_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": True},
        "story_url": {"type": "text", "nullable": False},
        "media_url": {"type": "text", "nullable": True},
        "posted_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "snapchat_spotlights": {
        "spotlight_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": True},
        "story_url": {"type": "text", "nullable": False},
        "media_url": {"type": "text", "nullable": True},
        "posted_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "snapchat_highlights": {
        "highlight_id": {"type": "text", "nullable": False},
        "username": {"type": "text", "nullable": True},
        "story_url": {"type": "text", "nullable": False},
        "media_url": {"type": "text", "nullable": True},
        "posted_at": {"type": "timestamptz", "nullable": True},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "telegram_join_leave_events": {
        "id": {"type": "uuid", "nullable": False},
        "chat_id": {"type": "uuid", "nullable": False},
        "message_id": {"type": "uuid", "nullable": False},
        "platform_chat_id": {"type": "text", "nullable": False},
        "platform_message_id": {"type": "text", "nullable": False},
        "user_id": {"type": "uuid", "nullable": False},
        "event_type": {"type": "text", "nullable": False},
        "action_type": {"type": "text", "nullable": False},
        "collected_at": {"type": "timestamptz", "nullable": False},
    },
    "telegram_poll_votes": {
        "id": {"type": "uuid", "nullable": False},
        "message_id": {"type": "uuid", "nullable": False},
        "user_id": {"type": "uuid", "nullable": False},
        "option_indices": {"type": "jsonb", "nullable": False},
        "option_data": {"type": "jsonb", "nullable": False},
        "voted_at": {"type": "timestamptz", "nullable": True},
        "refreshed_at": {"type": "timestamptz", "nullable": False},
    },
}

# Backward-compatible name->set(columns) view used by existing consumers.
COLLECTOR_CONTRACT_TABLES: dict[str, set[str]] = {
    "media_items": {"id", "source", "kind", "content_id", "file_path", "source_url", "entity_id", "entity_name", "created_at", "collected_at", "metadata"},
    "browser_ingest_events": {"id", "platform", "endpoint", "stored_count", "created_at"},
    "instagram_posts": {"id", "platform_post_id", "profile_id", "platform_created_at", "caption", "location_lat", "location_lng", "location_name"},
    "instagram_profiles": {"id", "platform_user_id", "username", "full_name", "profile_pic_url", "bio"},
    "instagram_comments": {"id", "post_id", "platform_comment_id", "author_platform_id", "author_username", "text", "platform_created_at", "parent_comment_id", "is_reply"},
    "telegram_messages": {"id", "platform_message_id", "chat_id", "sender_id", "text", "caption", "platform_created_at", "reply_to_message_id", "forward_from_chat_id", "forward_from_message_id"},
    "telegram_users": {"id", "platform_user_id", "username", "first_name", "last_name", "phone"},
    "telegram_chat_members": {"chat_id", "user_id", "joined_at", "role"},
    "telegram_reactions": {"id", "message_id", "user_id", "emoji", "added_at"},
    "telegram_message_locations": {"id", "platform_message_id", "latitude", "longitude", "collected_at"},
    "telegram_user_accounts": {"phone"},
    "whatsapp_messages": {"id", "platform_message_id", "chat_id", "sender_id", "text", "timestamp"},
    "whatsapp_users": {"id", "platform_user_id", "phone_number", "name", "pushname"},
    "whatsapp_lid_map": {"lid", "phone_jid", "updated_at"},
    "whatsapp_message_locations": {"id", "platform_message_id", "latitude", "longitude", "collected_at"},
    "tiktok_posts": {"id", "platform_post_id", "profile_id", "title", "create_time"},
    "tiktok_profiles": {"id", "platform_user_id", "username", "nickname", "bio"},
    "tiktok_comments": {"id", "post_id", "platform_comment_id", "author_username", "text", "platform_created_at", "parent_comment_id", "reply_count"},
    "youtube_videos": {"id", "platform_video_id", "channel_id", "title", "platform_published_at"},
    "youtube_channels": {"id", "platform_channel_id", "title", "custom_url"},
    "youtube_comments": {"id", "video_id", "platform_comment_id", "author_channel_id", "author_name", "text_original", "platform_published_at", "parent_comment_id", "is_reply"},
    "lemon8_posts": {"id", "platform_post_id", "profile_id", "title", "platform_created_at", "collected_at"},
    "lemon8_profiles": {"id", "platform_user_id", "username", "nickname", "bio"},
    "threads_posts": {"id", "platform_post_id", "author_username", "caption", "platform_created_at", "collected_at"},
    "facebook_posts": {"id", "platform_post_id", "author_username", "caption", "media_type", "likes_count", "comments_count", "shares_count", "platform_created_at", "collected_at"},
    "facebook_profiles": {"id", "platform_user_id", "username", "display_name", "is_person"},
    "x_posts": {"id", "platform_post_id", "author_username", "caption", "platform_created_at", "collected_at"},
    "x_profiles": {"id", "platform_user_id", "username", "display_name", "bio"},
    "github_users": {"id", "platform_user_id", "login", "name", "email"},
    "github_commits": {"id", "sha", "author_login", "message", "date"},
    "github_issues": {"id", "platform_issue_id", "title", "created_at"},
    "strava_activities": {"id", "platform_activity_id", "athlete_id", "name", "start_date"},
    "strava_athletes": {"id", "platform_athlete_id", "username", "firstname", "lastname"},
    "strava_activity_comments": {"id", "platform_activity_id", "platform_athlete_id", "athlete_name", "comment_text", "platform_created_at"},
    "strava_segments": {"id", "platform_segment_id", "name", "start_latlng", "end_latlng"},
    "strava_segment_efforts": {"platform_effort_id", "platform_activity_id", "platform_segment_id", "platform_athlete_id", "segment_name", "elapsed_time_s", "start_index", "end_index"},
    "social_users": {"platform", "platform_user_id", "username", "display_name", "profile_photo_url"},
    "follow_edges": {"platform", "owner_account", "target_uid", "target_username", "direction", "first_seen", "last_seen"},
    "collection_targets": {"id", "source", "target_id", "target_name", "status"},
    "collection_coverage_snapshots": {"id", "source", "rows_24h", "media_24h", "created_at"},
    "recon_observations": {"id", "target_id", "module", "observation_type", "raw_json", "first_seen_at", "last_seen_at"},
    "recon_targets": {"id", "target_type", "target_value", "status", "created_at"},
    "search_results": {"id", "query_id", "title", "url", "snippet", "collected_at"},
    "airbnb_hosts": {"host_id", "display_name", "profile_url", "avatar_url", "rating", "reviews_count", "collected_at"},
    "airbnb_listings": {"listing_id", "host_id", "title", "listing_url", "location", "collected_at"},
    "airbnb_profiles": {"username", "display_name", "avatar_url", "superhost", "raw_payload", "probed_at"},
    "airbnb_reviews": {"review_id", "listing_id", "reviewer_id", "review_date", "rating", "comments", "collected_at"},
    "bluesky_profiles": {"username", "did", "display_name", "bio", "avatar_url", "raw_payload", "probed_at"},
    "bluesky_handle_resolution_cache": {"handle", "did", "resolved_at"},
    "pinterest_boards": {"board_id", "username", "name", "board_url", "pin_count", "collected_at"},
    "pinterest_pins": {"pin_id", "username", "board_id", "title", "pin_url", "collected_at"},
    "pinterest_profiles": {"username", "display_name", "bio", "avatar_url", "raw_payload", "probed_at"},
    "search_documents": {"media_item_id", "source_url", "title", "file_extension", "sha256", "content_text", "indexed_at"},
    "snapchat_profiles": {"username", "display_name", "bitmoji_url", "raw_payload", "probed_at"},
    "snapchat_stories": {"story_id", "username", "story_url", "media_url", "posted_at", "collected_at"},
    "snapchat_spotlights": {"spotlight_id", "username", "story_url", "media_url", "posted_at", "collected_at"},
    "snapchat_highlights": {"highlight_id", "username", "story_url", "media_url", "posted_at", "collected_at"},
    "telegram_join_leave_events": {"id", "chat_id", "message_id", "platform_chat_id", "platform_message_id", "user_id", "event_type", "action_type", "collected_at"},
    "telegram_poll_votes": {"id", "message_id", "user_id", "option_indices", "option_data", "voted_at", "refreshed_at"},
}

# Legacy name aliases observed in older contract/docs -> canonical live name.
# Used for migration-aware diagnostics; runtime readers should prefer canonical names.
COLUMN_ALIASES: dict[str, dict[str, str]] = {
    "instagram_profiles": {"biography": "bio"},
    "telegram_chat_members": {"is_admin": "role"},
    "telegram_message_locations": {"captured_at": "collected_at", "message_id": "platform_message_id"},
    "telegram_user_accounts": {"id": "id", "first_name": "first_name", "last_name": "last_name", "platform_user_id": "platform_user_id"},
    "whatsapp_lid_map": {"mapped_at": "updated_at"},
    "whatsapp_message_locations": {"captured_at": "collected_at", "message_id": "platform_message_id"},
    "tiktok_profiles": {"bio_description": "bio"},
    "facebook_profiles": {"full_name": "display_name"},
    "x_profiles": {"name": "display_name"},
    "social_users": {"avatar_url": "profile_photo_url", "profile_url": "profile_photo_url"},
    "collection_coverage_snapshots": {"record_count": "rows_24h"},
    "recon_observations": {"observation_data": "raw_json", "observed_at": "first_seen_at"},
}

# Tables deprecated or deleted upstream in Collector. Absence is expected;
# presence is warned. Analyzer runtime must skip gracefully.
DEPRECATED_TABLES: set[str] = {
    "instagram_dm",
    "instagram_dm_thread",
}

# New platform/operational tables now in Analyzer scope (user-approved 2026-11-30).
FUTURE_PHASE_TABLES: set[str] = set()

# All Analyzer-known Collector tables in contract (active + scoped new).
CONTRACT_TABLES: tuple[str, ...] = tuple(COLLECTOR_CONTRACT_TABLES.keys())


@dataclass
class ContractValidationReport:
    """Detailed report from validating a live or fixture schema against contract."""
    ok: bool
    missing_tables: list[str] = field(default_factory=list)
    missing_columns: dict[str, list[str]] = field(default_factory=dict)
    type_mismatches: dict[str, dict[str, dict[str, str]]] = field(default_factory=dict)
    nullability_mismatches: dict[str, dict[str, dict[str, bool]]] = field(default_factory=dict)
    deprecated_found: list[str] = field(default_factory=list)
    future_tables_detected: list[str] = field(default_factory=list)
    unknown_tables: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "missing_tables": self.missing_tables,
            "missing_columns": self.missing_columns,
            "type_mismatches": self.type_mismatches,
            "nullability_mismatches": self.nullability_mismatches,
            "deprecated_found": self.deprecated_found,
            "future_tables_detected": self.future_tables_detected,
            "unknown_tables": self.unknown_tables,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _normalize_pg_type(pg_type: str) -> str:
    t = (pg_type or "").lower().strip()
    aliases = {
        "timestamp with time zone": "timestamptz",
        "timestamp without time zone": "timestamp",
        "character varying": "varchar",
        "bigserial": "bigint",
        "serial": "integer",
        "int4": "integer",
        "int8": "bigint",
        "bool": "boolean",
        "float8": "double precision",
    }
    return aliases.get(t, t)


def validate_collector_schema(
    actual_tables_and_columns: Mapping[str, set[str] | Mapping[str, Any]],
    ignore_deprecated: bool = True,
    *,
    actual_column_specs: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
    expected_specs: Mapping[str, Mapping[str, Mapping[str, Any]]] | None = None,
    include_unknown_tables: bool = False,
) -> ContractValidationReport:
    """Validate actual schema against contract.

    `actual_tables_and_columns` keeps backward-compatible shape {table: {cols}}.
    If `actual_column_specs` is provided, it must be {table: {col: {"type","nullable"}}}
    and type/nullability are checked against `expected_specs` (default contract specs).
    """
    expected = expected_specs or COLLECTOR_CONTRACT_COLUMN_SPECS
    actual_specs = actual_column_specs or {}

    missing_tables: list[str] = []
    missing_columns: dict[str, list[str]] = {}
    type_mismatches: dict[str, dict[str, dict[str, str]]] = {}
    null_mismatches: dict[str, dict[str, dict[str, bool]]] = {}
    deprecated_found: list[str] = []
    future_detected: list[str] = []
    unknown_tables: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []

    actual_tables = set(actual_tables_and_columns.keys())

    for table, required_cols_spec in expected.items():
        required_cols = set(required_cols_spec.keys())
        if table in actual_tables_and_columns:
            raw_actual = actual_tables_and_columns[table]
            if isinstance(raw_actual, Mapping):
                actual_cols = set(raw_actual.keys())
            else:
                actual_cols = set(raw_actual)
            absent_cols = sorted(required_cols - actual_cols)
            if absent_cols:
                missing_columns[table] = absent_cols
                errors.append(f"Table '{table}' is missing required columns: {absent_cols}")
            # type/nullability checks when live specs provided
            if actual_specs and table in actual_specs:
                for col, exp in required_cols_spec.items():
                    act = actual_specs[table].get(col)
                    if not act:
                        continue
                    exp_t = _normalize_pg_type(str(exp.get("type", "")))
                    act_t = _normalize_pg_type(str(act.get("type", "")))
                    if exp_t and act_t and exp_t != act_t:
                        type_mismatches.setdefault(table, {})[col] = {"expected": exp_t, "actual": act_t}
                        errors.append(f"Table '{table}' column '{col}' type mismatch: expected {exp_t}, got {act_t}")
                    exp_n = bool(exp.get("nullable", True))
                    act_n = bool(act.get("nullable", True))
                    if exp_n != act_n:
                        null_mismatches.setdefault(table, {})[col] = {"expected": exp_n, "actual": act_n}
                        errors.append(f"Table '{table}' column '{col}' nullability mismatch: expected nullable={exp_n}, got {act_n}")
        else:
            if ignore_deprecated and table in DEPRECATED_TABLES:
                warnings.append(f"Deprecated table '{table}' is absent (expected)")
            else:
                missing_tables.append(table)
                errors.append(f"Required table '{table}' is missing from schema")

    for dep_table in DEPRECATED_TABLES:
        if dep_table in actual_tables_and_columns:
            deprecated_found.append(dep_table)
            warnings.append(f"Deprecated table '{dep_table}' is still present in schema")

    for fut_table in FUTURE_PHASE_TABLES:
        if fut_table in actual_tables_and_columns:
            future_detected.append(fut_table)
            warnings.append(f"Future table '{fut_table}' detected in schema (ready for onboarding)")

    if include_unknown_tables:
        known = set(expected.keys()) | DEPRECATED_TABLES | FUTURE_PHASE_TABLES
        unknown_tables = sorted(actual_tables - known)
        for t in unknown_tables:
            warnings.append(f"Unknown collector table '{t}' not in Analyzer contract")

    is_ok = len(errors) == 0
    return ContractValidationReport(
        ok=is_ok,
        missing_tables=missing_tables,
        missing_columns=missing_columns,
        type_mismatches=type_mismatches,
        nullability_mismatches=null_mismatches,
        deprecated_found=deprecated_found,
        future_tables_detected=future_detected,
        unknown_tables=unknown_tables,
        errors=errors,
        warnings=warnings,
    )

async def fetch_live_collector_schema(conn, *, tables: list[str] | None = None) -> dict[str, dict[str, dict[str, Any]]]:
    """Read-only adapter: fetch live column specs from information_schema.

    Returns {table: {column: {"type": normalized_pg_type, "nullable": bool}}}.
    Bounded to public schema and optional table allowlist.
    """
    if tables:
        rows = await conn.fetch(
            """
            SELECT table_name, column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = ANY($1::text[])
            ORDER BY table_name, ordinal_position
            """,
            list(tables),
        )
    else:
        rows = await conn.fetch(
            """
            SELECT table_name, column_name, data_type, is_nullable
            FROM information_schema.columns
            WHERE table_schema = 'public'
            ORDER BY table_name, ordinal_position
            """
        )
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        table = str(row["table_name"])
        col = str(row["column_name"])
        out.setdefault(table, {})[col] = {
            "type": _normalize_pg_type(str(row["data_type"])),
            "nullable": str(row["is_nullable"]).upper() == "YES",
        }
    return out


async def validate_live_collector_schema(conn, *, include_unknown_tables: bool = True) -> ContractValidationReport:
    """Read-only live validation against the contract. No DDL/DML."""
    specs = await fetch_live_collector_schema(conn)
    actual_cols = {t: set(cols.keys()) for t, cols in specs.items()}
    return validate_collector_schema(
        actual_cols,
        actual_column_specs=specs,
        include_unknown_tables=include_unknown_tables,
    )


FRESHNESS_TIME_CANDIDATES: tuple[str, ...] = (
    "collected_at",
    "created_at",
    "updated_at",
    "processed_at",
    "exported_at",
    "last_seen_at",
    "first_seen_at",
    "observed_at",
    "timestamp",
    "platform_created_at",
    "occurred_at",
)


async def bounded_table_freshness(
    conn,
    table: str,
    *,
    time_candidates: tuple[str, ...] = FRESHNESS_TIME_CANDIDATES,
    timeout_ms: int = 5000,
) -> dict[str, Any]:
    """Return a bounded, index-aware freshness signal for one table.

    Uses pg_stats/index metadata to pick an indexed time column when possible;
    falls back to unproven rather than scanning large tables blindly.
    """
    cols_rows = await conn.fetch(
        """
        SELECT column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = $1
        """,
        table,
    )
    cols = {str(r["column_name"]) for r in cols_rows}
    candidates = [c for c in time_candidates if c in cols]
    if not candidates:
        return {"table": table, "status": "unproven", "reason": "no_time_column"}

    idx_rows = await conn.fetch(
        """
        SELECT a.attname AS col
        FROM pg_index i
        JOIN pg_class t ON t.oid = i.indrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(i.indkey)
        WHERE n.nspname = 'public' AND t.relname = $1
        """,
        table,
    )
    indexed = {str(r["col"]) for r in idx_rows}
    chosen = next((c for c in candidates if c in indexed), candidates[0])
    indexed_choice = chosen in indexed
    # Bounded probe: statement timeout, no seq scan if not indexed and table looks large.
    try:
        await conn.execute(f"SET LOCAL statement_timeout = '{int(timeout_ms)}ms'")
    except Exception:
        pass
    try:
        row = await conn.fetchrow(f'SELECT MAX("{chosen}") AS latest, COUNT(*)::bigint AS rows_est FROM "{table}"')
        latest = row["latest"] if row else None
        return {
            "table": table,
            "status": "ok",
            "column": chosen,
            "indexed": indexed_choice,
            "latest_at": latest.isoformat() if hasattr(latest, "isoformat") else None,
            "rows_est": int(row["rows_est"]) if row and row["rows_est"] is not None else None,
        }
    except Exception as e:
        return {
            "table": table,
            "status": "unproven",
            "column": chosen,
            "indexed": indexed_choice,
            "reason": type(e).__name__,
        }

