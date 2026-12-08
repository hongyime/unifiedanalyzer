"""
Phase 4B: Cross-platform content fingerprinting.

Aggregates text content from all platforms per entity, extracts style
features, and detects entities with suspiciously similar writing patterns
(potential same-person signals).

Sources: TikTok descriptions, YouTube descriptions, Telegram messages,
         WhatsApp messages, Lemon8 descriptions.
"""
import os
import re
import json
import logging
from collections import Counter
from math import sqrt

from src.db.connection import get_analyzer_pool, get_collector_pool

logger = logging.getLogger(__name__)

_MIN_TOKENS = 50            # skip entities with too little text
_SIM_THRESHOLD = 0.80       # cosine similarity for same-person signal
_MIN_SHARED_VOCAB = 8       # minimum shared vocab words for meaningful comparison
_MIN_VOCAB_RICHNESS = 0.06  # both entities must have vocab_richness ≥ this; filters out boilerplate template content

STOPWORDS = frozenset({
    "i", "me", "my", "we", "our", "you", "your", "he", "him", "his", "she",
    "her", "it", "its", "they", "them", "their", "what", "which", "who",
    "this", "that", "these", "those", "am", "is", "are", "was", "were",
    "be", "been", "being", "have", "has", "had", "do", "does", "did",
    "a", "an", "the", "and", "but", "if", "or", "of", "at", "by", "for",
    "with", "to", "from", "in", "out", "on", "up", "so", "as", "into",
    "not", "no", "can", "will", "just", "more", "also", "get", "go",
    "one", "all", "new", "like", "about", "than", "then", "some", "would",
    "there", "when", "where", "how", "much", "well", "now", "only", "even",
    "very", "over", "such", "here", "too", "any", "each", "other",
    "la", "de", "el", "en", "que", "es", "un", "los", "dan", "di", "yang",
    "im", "dont", "cant", "its", "ive", "id", "s", "t", "re", "ve", "ll",
})

# Words from "free music credit" disclaimers and generic vlog intro/outro/CTA
# phrasing (e.g. "hey guys, back with another vlog, hope you enjoy, free
# music from X, copyright disclaimer..."). Two unrelated creators who both
# use royalty-free music and talk in the same vlog register can clear
# _SIM_THRESHOLD on this vocabulary alone with zero personally-distinctive
# overlap. Excluded ONLY from the similarity-comparison vocab in
# _cosine_sim/_MIN_SHARED_VOCAB below — stored fingerprint stats
# (vocab_size, vocab_richness, top_words) are computed from the full
# vocab and are unaffected.
_BOILERPLATE_WORDS = frozenset({
    # music/copyright credit boilerplate
    "music", "audio", "song", "songs", "track", "tracks", "copyright",
    "disclaimer", "infringement", "intended", "belong", "rightful",
    "owner", "owners", "credit", "credits", "artist", "feat", "ft",
    "license", "licensed", "royalty", "free",
    # vlog intro/outro/CTA boilerplate
    "hey", "hi", "guys", "everyone", "everybody", "welcome", "back",
    "another", "vlog", "video", "videos", "enjoy", "enjoyed", "hope",
    "hoping", "today", "finally", "thanks", "thank", "watching",
    "subscribe", "subscribed", "channel", "comment", "comments",
    "follow", "instagram", "ig",
})

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
MENTION_RE = re.compile(r"@\w+")
HASHTAG_RE = re.compile(r"#\w+")
EMOJI_RE = re.compile(
    "[\U0001f600-\U0001f64f\U0001f300-\U0001f5ff\U0001f680-\U0001f6ff"
    "\U0001f1e0-\U0001f1ff\U00002702-\U000027b0\U0001f900-\U0001f9ff"
    "\U0001fa00-\U0001fa6f\U0001fa70-\U0001faff\U00002600-\U000026ff]+",
    flags=re.UNICODE,
)


def _decode_meta(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (str, bytes)):
        try:
            result = json.loads(raw)
            return result if isinstance(result, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def _tokenize(text: str) -> list[str]:
    text = URL_RE.sub("", text)
    text = MENTION_RE.sub("", text)
    text = HASHTAG_RE.sub("", text)
    text = EMOJI_RE.sub("", text)
    text = text.lower()
    return [t for t in re.findall(r"\b[a-z]{2,20}\b", text) if t not in STOPWORDS]


def _compute_fingerprint(texts: list[str]) -> dict | None:
    all_tokens: list[str] = []
    total_chars = 0
    total_posts = len(texts)
    exclamations = 0
    questions = 0
    caps_chars = 0
    total_alpha = 0
    emoji_count = 0
    hashtag_count = 0

    for text in texts:
        all_tokens.extend(_tokenize(text))
        total_chars += len(text)
        exclamations += text.count("!")
        questions += text.count("?")
        alpha = re.findall(r"[a-zA-Z]", text)
        caps_chars += sum(1 for c in alpha if c.isupper())
        total_alpha += len(alpha)
        emoji_count += len(EMOJI_RE.findall(text))
        hashtag_count += len(HASHTAG_RE.findall(text))

    if len(all_tokens) < _MIN_TOKENS:
        return None

    token_count = len(all_tokens)
    vocab = Counter(all_tokens)
    top_words = [w for w, _ in vocab.most_common(30)]

    return {
        "token_count": token_count,
        "vocab_size": len(vocab),
        "vocab_richness": round(len(vocab) / token_count, 3),
        "avg_post_length": round(total_chars / total_posts) if total_posts else 0,
        "avg_words_per_post": round(token_count / total_posts) if total_posts else 0,
        "exclamation_per_100": round(exclamations / token_count * 100, 2),
        "question_per_100": round(questions / token_count * 100, 2),
        "caps_ratio": round(caps_chars / total_alpha, 3) if total_alpha else 0,
        "emoji_per_post": round(emoji_count / total_posts, 2) if total_posts else 0,
        "hashtag_per_post": round(hashtag_count / total_posts, 2) if total_posts else 0,
        "top_words": top_words,
        "post_count": total_posts,
        "_vocab_counter": dict(vocab.most_common(50)),
    }


def _cosine_sim(a: dict, b: dict) -> float:
    """Cosine similarity of two word-count dicts."""
    all_words = set(a) | set(b)
    dot = sum(a.get(w, 0) * b.get(w, 0) for w in all_words)
    mag_a = sqrt(sum(v * v for v in a.values()))
    mag_b = sqrt(sum(v * v for v in b.values()))
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)) or default)
    except ValueError:
        return default


async def fingerprint_content() -> dict:
    collector = get_collector_pool()
    analyzer = get_analyzer_pool()

    # --- Build entity lookup ---
    async with analyzer.acquire() as conn:
        links = await conn.fetch(
            "SELECT entity_id::text, source, platform_id FROM entity_platform_links"
        )
        pid_to_entity: dict[tuple[str, str], str] = {
            (l["source"], l["platform_id"]): l["entity_id"] for l in links
        }

        existing_rows = await conn.fetch(
            "SELECT entity_id::text, metadata FROM behavioral_profiles"
        )
        existing_meta: dict[str, dict] = {
            row["entity_id"]: _decode_meta(row["metadata"]) for row in existing_rows
        }

    # --- Collect text per entity ---
    entity_texts: dict[str, list[str]] = {}

    def _add(eid: str | None, text: str | None) -> None:
        if eid and text and text.strip():
            entity_texts.setdefault(eid, []).append(text.strip())

    # Each source is read only for accounts linked to an entity (unlinked rows
    # were discarded anyway) and capped to the newest N texts per account,
    # truncated. Loading every telegram message (2.3M rows) into Python
    # OOM-killed the 1.5 GB scheduler in this phase (2026-12-08).
    max_texts = _env_int("CONTENT_FINGERPRINT_MAX_TEXTS_PER_ENTITY", 500)
    max_chars = _env_int("CONTENT_FINGERPRINT_MAX_CHARS", 2000)

    def _linked(source: str) -> list[str]:
        return [pid for (src, pid) in pid_to_entity if src == source and pid]

    async def _load(conn, label: str, source: str, pid_expr: str, text_expr: str,
                    from_sql: str, where_sql: str, time_expr: str, pids: list[str]):
        if not pids:
            return []
        try:
            return await conn.fetch(f"""
                SELECT pid, text FROM (
                    SELECT {pid_expr} AS pid, LEFT({text_expr}, $3) AS text,
                           row_number() OVER (
                               PARTITION BY {pid_expr} ORDER BY {time_expr} DESC NULLS LAST
                           ) AS rn
                    FROM {from_sql}
                    WHERE {where_sql} AND {pid_expr} = ANY($1::text[])
                ) x
                WHERE rn <= $2
            """, pids, max_texts, max_chars)
        except Exception:
            logger.warning("%s content load failed", label, exc_info=True)
            return []

    async with collector.acquire() as conn:
        for r in await _load(
            conn, "TikTok", "tiktok", "tp.platform_user_id", "p.description",
            "tiktok_posts p JOIN tiktok_profiles tp ON p.profile_id = tp.id",
            "p.description IS NOT NULL AND p.description != ''", "p.create_time",
            _linked("tiktok"),
        ):
            _add(pid_to_entity.get(("tiktok", r["pid"])), r["text"])

        for r in await _load(
            conn, "YouTube", "youtube", "ch.platform_channel_id", "v.description",
            "youtube_videos v JOIN youtube_channels ch ON v.channel_id = ch.id",
            "v.description IS NOT NULL AND length(v.description) > 20",
            "v.platform_published_at", _linked("youtube"),
        ):
            _add(pid_to_entity.get(("youtube", r["pid"])), r["text"])

        for r in await _load(
            conn, "Telegram", "telegram", "u.platform_user_id", "m.text",
            "telegram_messages m JOIN telegram_users u ON m.sender_id = u.id",
            "m.text IS NOT NULL AND length(m.text) > 5", "m.platform_created_at",
            _linked("telegram"),
        ):
            _add(pid_to_entity.get(("telegram", r["pid"])), r["text"])

        # WhatsApp: senders may be @lid ids; resolve via lid_map, and query
        # both the linked phone jids and every lid that maps to one.
        try:
            lid_rows = await conn.fetch("SELECT lid, phone_jid FROM whatsapp_lid_map")
        except Exception:
            logger.warning("WhatsApp lid map load failed", exc_info=True)
            lid_rows = []
        lid_map = {r["lid"]: r["phone_jid"] for r in lid_rows}
        wa_linked = set(_linked("whatsapp"))
        wa_raw = sorted(wa_linked | {lid for lid, jid in lid_map.items() if jid in wa_linked})
        for r in await _load(
            conn, "WhatsApp", "whatsapp", "u.platform_user_id", "m.text",
            "whatsapp_messages m JOIN whatsapp_users u ON m.sender_id = u.id",
            "m.text IS NOT NULL AND length(m.text) > 5 AND m.from_me = false",
            "m.timestamp", wa_raw,
        ):
            raw_pid = r["pid"] or ""
            pid = lid_map.get(raw_pid, raw_pid) if "@lid" in raw_pid else raw_pid
            _add(pid_to_entity.get(("whatsapp", pid)), r["text"])

        for r in await _load(
            conn, "Lemon8", "lemon8", "lp.platform_user_id", "p.description",
            "lemon8_posts p JOIN lemon8_profiles lp ON p.profile_id = lp.id",
            "p.description IS NOT NULL AND p.description != ''",
            "p.platform_created_at", _linked("lemon8"),
        ):
            _add(pid_to_entity.get(("lemon8", r["pid"])), r["text"])

        for r in await _load(
            conn, "Instagram", "instagram", "ip.platform_user_id", "p.caption",
            "instagram_posts p JOIN instagram_profiles ip ON p.profile_id = ip.id",
            "p.caption IS NOT NULL AND p.caption != ''",
            "p.platform_created_at", _linked("instagram"),
        ):
            _add(pid_to_entity.get(("instagram", r["pid"])), r["text"])

    # --- Compute fingerprints ---
    fingerprints: dict[str, dict] = {}
    for entity_id, texts in entity_texts.items():
        fp = _compute_fingerprint(texts)
        if fp:
            fingerprints[entity_id] = fp

    stats = {"entities_fingerprinted": len(fingerprints), "similarity_signals": 0}

    # --- Pairwise similarity comparison ---
    entity_ids = list(fingerprints)
    new_signals: list[tuple] = []
    for i, eid_a in enumerate(entity_ids):
        for eid_b in entity_ids[i + 1:]:
            vocab_a = fingerprints[eid_a]["_vocab_counter"]
            vocab_b = fingerprints[eid_b]["_vocab_counter"]
            # Skip pairs where either entity has low vocab diversity — template/boilerplate false positive risk
            if fingerprints[eid_a]["vocab_richness"] < _MIN_VOCAB_RICHNESS or fingerprints[eid_b]["vocab_richness"] < _MIN_VOCAB_RICHNESS:
                continue
            # Comparison-only vocab: strip creator-boilerplate words so shared
            # music-credit/vlog-CTA vocabulary doesn't drive similarity.
            comp_a = {w: c for w, c in vocab_a.items() if w not in _BOILERPLATE_WORDS}
            comp_b = {w: c for w, c in vocab_b.items() if w not in _BOILERPLATE_WORDS}
            shared = set(comp_a) & set(comp_b)
            if len(shared) < _MIN_SHARED_VOCAB:
                continue
            sim = _cosine_sim(comp_a, comp_b)
            if sim >= _SIM_THRESHOLD:
                new_signals.append((
                    eid_a,
                    "content_similarity",
                    "multi",
                    None, None, None,
                    "multi",
                    eid_b,
                    f"cosine:{sim:.3f}",
                    round(sim * 0.9, 3),
                ))
                stats["similarity_signals"] += 1

    # --- Persist fingerprints and signals ---
    async with analyzer.acquire() as conn:
        for entity_id, fp in fingerprints.items():
            stored_fp = {k: v for k, v in fp.items() if k != "_vocab_counter"}
            existing = await conn.fetchrow(
                "SELECT id, metadata FROM behavioral_profiles WHERE entity_id = $1::uuid",
                entity_id,
            )
            if existing:
                meta = _decode_meta(existing["metadata"])
                meta["content_fingerprint"] = stored_fp
                await conn.execute("""
                    UPDATE behavioral_profiles
                    SET metadata = $1::jsonb, updated_at = NOW()
                    WHERE entity_id = $2::uuid
                """, json.dumps(meta, default=str), entity_id)
            else:
                await conn.execute("""
                    INSERT INTO behavioral_profiles (entity_id, metadata)
                    VALUES ($1::uuid, $2::jsonb)
                    ON CONFLICT (entity_id) DO UPDATE SET
                        metadata = $2::jsonb, updated_at = NOW()
                """, entity_id, json.dumps({"content_fingerprint": stored_fp}, default=str))

        # Clear old content_similarity signals and re-insert
        await conn.execute(
            "DELETE FROM identity_signals WHERE signal_type = 'content_similarity'"
        )
        if new_signals:
            await conn.executemany("""
                INSERT INTO identity_signals
                    (entity_id, signal_type, source_platform, source_table, source_column,
                     source_record_id, target_platform, target_record_id, value, confidence)
                VALUES ($1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            """, new_signals)

    logger.info("Content fingerprint: %s", stats)
    return stats
