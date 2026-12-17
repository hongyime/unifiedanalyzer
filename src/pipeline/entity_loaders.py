"""Entity-resolver loaders + normalization split from entity_resolver.py (T05)."""
import re
import logging
import unicodedata
from dataclasses import dataclass, field

from src.db.connection import get_collector_pool

logger = logging.getLogger(__name__)


USERNAME_STRIP_CHARS = "._-"
NAME_FUZZY_MIN_SCORE = 85
# P1-1 (identity_system_review_plan.md): name-only linking (no corroborating
# signal — Phase 4.5 WhatsApp attach) is the single biggest false-merge source
# (real_name_fuzzy is ~93% of all identity_signals). Demote it: require a
# distinctive full name (2+ tokens, not a lone common first name) AND a stricter
# fuzzy threshold before matching two people on name alone.
NAME_FUZZY_MIN_SCORE_NAME_ONLY = 90
MIN_NAME_TOKENS = 2
MIN_NAME_LENGTH = 5
# A normalized username shared by more than this many accounts is treated as a
# COMMON handle (likely different people) — those accounts are NOT clustered.
COMMON_USERNAME_ACCOUNTS = 10
# If a (digit-stripped) handle maps to more than this many distinct entities, it's
# too common to be useful cross-entity evidence — skip the username_similar links.
SIMILAR_USERNAME_MAX_ENTITIES = 5
CONFIDENCE_THRESHOLD = 0.85
MIN_SIGNALS = 2


@dataclass
class PlatformProfile:
    source: str
    platform_id: str
    username: str | None = None
    name: str | None = None
    email: str | None = None
    phone: str | None = None


@dataclass
class SignalMatch:
    signal_type: str
    source_platform: str
    target_platform: str
    source_record_id: str
    target_record_id: str
    value: str
    confidence: float


@dataclass
class EntityCandidate:
    profiles: list[PlatformProfile] = field(default_factory=list)
    signals: list[SignalMatch] = field(default_factory=list)
    merge_policy_key: tuple[str, ...] | None = None


DEFAULT_USERNAME_RE = re.compile(r"^user\d*$", re.IGNORECASE)
MIN_NORMALIZED_LENGTH = 3


def normalize_username(username: str | None) -> str | None:
    if not username:
        return None
    if DEFAULT_USERNAME_RE.match(username):
        return None
    if " " in username.strip():
        return None
    u = username.lower().strip()
    for ch in USERNAME_STRIP_CHARS:
        u = u.replace(ch, "")
    u = re.sub(r"\d+$", "", u)
    if not u or len(u) < MIN_NORMALIZED_LENGTH:
        return None
    return u


def normalize_username_strict(username: str | None) -> str | None:
    """Like normalize_username but KEEPS trailing digits — only case + punctuation
    (._-) are normalized. So "john_smith" == "johnsmith" (punctuation variant, same
    person) but "hongyime" != "bryanseah" (digit-suffix variant, treated as
    potentially DIFFERENT people). Phase 1 clusters on this strict key so only
    genuinely-same handles auto-merge; digit-variants are surfaced as cross-entity
    candidates instead (see username_similar)."""
    if not username:
        return None
    if DEFAULT_USERNAME_RE.match(username):
        return None
    if " " in username.strip():
        return None
    u = username.lower().strip()
    for ch in USERNAME_STRIP_CHARS:
        u = u.replace(ch, "")
    if not u or len(u) < MIN_NORMALIZED_LENGTH:
        return None
    return u


def _name_for_match(name: str) -> str:
    """Drop emoji/contact decorations so 'Jason Teh 🍤' matches 'Jason Teh'."""
    cleaned = "".join(
        ch for ch in name
        if ch not in "\ufe0e\ufe0f"
        and unicodedata.category(ch) not in {"So", "Sk", "Cs", "Cf"}
    )
    return " ".join(cleaned.split())


def name_is_distinctive(name: str | None) -> bool:
    """P1-1: gate name-ONLY identity linking on a distinctive full name. A lone
    common first name ("Mike") matching another "Mike" is not evidence two
    accounts are the same person; a full "Jane Halloran" match is much stronger.
    Require >= MIN_NAME_TOKENS whitespace-separated tokens and a reasonable
    length. Used only where a name match is the sole linking signal (Phase 4.5);
    paths that already require a second corroborating signal (Phase 4) don't need
    this gate but pass through it cheaply as extra safety."""
    if not name:
        return False
    stripped = name.strip()
    if len(stripped) < MIN_NAME_LENGTH:
        return False
    tokens = [t for t in stripped.split() if t]
    return len(tokens) >= MIN_NAME_TOKENS


def name_block_keys(name: str) -> set[str]:
    """P2-2 (identity_system_review_plan.md): candidate-generation block keys for
    name matching — the first 3 chars of each length>=3 token, lowercased. Two
    names with token_sort_ratio >= NAME_FUZZY_MIN_SCORE_NAME_ONLY must share
    near-identical tokens, hence at least one block key, so restricting fuzzy
    comparison to entities sharing a key prunes the O(n*m) all-pairs scan (28k+
    WhatsApp profiles x all entities) without dropping real matches."""
    keys: set[str] = set()
    for tok in name.lower().split():
        if len(tok) >= 3:
            keys.add(tok[:3])
    return keys


def parse_whatsapp_phone(jid: str) -> str | None:
    if not jid or "@lid" in jid or jid.startswith("status@"):
        return None
    phone_part = jid.split("@")[0]
    if re.match(r"^\d{7,15}$", phone_part):
        return phone_part
    return None


async def load_collection_targets() -> list[dict]:
    pool = get_collector_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT source, target_id, target_name FROM collection_targets WHERE status != 'disabled'"
        )
    return [dict(r) for r in rows]


async def load_platform_profiles() -> tuple[dict[str, list[PlatformProfile]], list[PlatformProfile]]:
    """Load all profiles from collector DB, grouped by normalized username.
    Returns (by_username, no_username) — the second list holds profiles
    without usernames (WhatsApp) that need special handling."""
    pool = get_collector_pool()
    profiles: list[PlatformProfile] = []

    async with pool.acquire() as conn:
        for row in await conn.fetch(
            "SELECT platform_user_id::text, login, name, email FROM github_users"
        ):
            profiles.append(PlatformProfile(
                source="github",
                platform_id=str(row["platform_user_id"]),
                username=row["login"],
                name=row["name"],
                email=row["email"],
            ))

        for row in await conn.fetch(
            "SELECT platform_user_id, username, full_name FROM instagram_profiles"
        ):
            profiles.append(PlatformProfile(
                source="instagram",
                platform_id=row["platform_user_id"],
                username=row["username"],
                name=row["full_name"],
            ))

        for row in await conn.fetch(
            # SYNC #40: exclude bots — a shared bot contact is not identity
            # evidence and can falsely merge unrelated people.
            "SELECT platform_user_id, username, first_name, last_name FROM telegram_users "
            "WHERE NOT COALESCE(is_bot, false)"
        ):
            name_parts = [row["first_name"] or "", row["last_name"] or ""]
            name = " ".join(p for p in name_parts if p).strip() or None
            profiles.append(PlatformProfile(
                source="telegram",
                platform_id=row["platform_user_id"],
                username=row["username"],
                name=name,
            ))

        for row in await conn.fetch(
            "SELECT platform_athlete_id::text, username, firstname, lastname FROM strava_athletes"
        ):
            name_parts = [row["firstname"] or "", row["lastname"] or ""]
            name = " ".join(p for p in name_parts if p).strip() or None
            profiles.append(PlatformProfile(
                source="strava",
                platform_id=str(row["platform_athlete_id"]),
                username=row["username"],
                name=name,
            ))

        for row in await conn.fetch(
            "SELECT platform_channel_id, title, custom_url FROM youtube_channels"
        ):
            profiles.append(PlatformProfile(
                source="youtube",
                platform_id=row["platform_channel_id"],
                username=row["custom_url"],
                name=row["title"],
            ))

        for row in await conn.fetch(
            "SELECT platform_user_id, username, nickname FROM tiktok_profiles"
        ):
            profiles.append(PlatformProfile(
                source="tiktok",
                platform_id=row["platform_user_id"],
                username=row["username"],
                name=row["nickname"],
            ))

        for row in await conn.fetch(
            "SELECT platform_user_id, username, nickname FROM lemon8_profiles"
        ):
            profiles.append(PlatformProfile(
                source="lemon8",
                platform_id=row["platform_user_id"],
                username=row["username"],
                name=row["nickname"],
            ))

        try:
            for row in await conn.fetch(
                "SELECT did, username, display_name, bio FROM bluesky_profiles "
                "WHERE username IS NOT NULL AND username <> ''"
            ):
                profiles.append(PlatformProfile(
                    source="bluesky",
                    platform_id=row["did"] or row["username"],
                    username=row["username"],
                    name=row["display_name"],
                ))
        except Exception:
            logger.debug("bluesky_profiles unavailable; skipping bluesky profile load", exc_info=True)

        # threads: a threads handle IS the same Meta account's instagram handle,
        # so keying threads authors by username lets them cluster with instagram
        # (guaranteed same-person). No numeric id -> platform_id = username.
        # (SYNC #30/#34)
        for row in await conn.fetch(
            "SELECT DISTINCT author_username FROM threads_posts "
            "WHERE author_username IS NOT NULL AND author_username <> ''"
        ):
            profiles.append(PlatformProfile(
                source="threads", platform_id=row["author_username"],
                username=row["author_username"], name=None,
            ))
        try:
            x_rows = await conn.fetch(
                """
                SELECT platform_user_id, username, display_name
                FROM x_profiles
                WHERE platform_user_id IS NOT NULL AND platform_user_id <> ''
                """
            )
        except Exception:
            logger.debug("x_profiles unavailable; falling back to x_posts authors", exc_info=True)
            x_rows = await conn.fetch(
                "SELECT DISTINCT author_username AS platform_user_id, author_username AS username, NULL::text AS display_name "
                "FROM x_posts WHERE author_username IS NOT NULL AND author_username <> ''"
            )
        for row in x_rows:
            profiles.append(PlatformProfile(
                source="x", platform_id=row["platform_user_id"],
                username=row["username"], name=row["display_name"],
            ))

        try:
            fb_rows = await conn.fetch(
                """
                SELECT platform_user_id, username, display_name,
                       COALESCE(is_person, true) AS is_person
                FROM facebook_profiles
                WHERE platform_user_id IS NOT NULL AND platform_user_id <> ''
                  AND COALESCE(is_person, true)
                """
            )
        except Exception:
            logger.debug("facebook_profiles unavailable; skipping facebook profile load", exc_info=True)
            fb_rows = []
        for row in fb_rows:
            if row["is_person"] is False:
                continue
            profiles.append(PlatformProfile(
                source="facebook", platform_id=row["platform_user_id"],
                username=row["username"], name=row["display_name"],
            ))

        for row in await conn.fetch(
            "SELECT platform_user_id, name, pushname FROM whatsapp_users"
        ):
            puid = row["platform_user_id"]
            if not puid or "@lid" in puid or puid.startswith("status@"):
                continue
            if "@newsletter" in puid or "@g.us" in puid or "@broadcast" in puid:
                continue
            display = row["name"] or row["pushname"] or ""
            phone = parse_whatsapp_phone(puid)
            profiles.append(PlatformProfile(
                source="whatsapp",
                platform_id=puid,
                username=None,
                name=display if display.strip() else None,
                phone=phone,
            ))

        # social_users is the broad cross-platform user index (usernames seen in
        # comments / mentions / discovery, far beyond the primary profile tables).
        # Feed every allowlisted row with a usable native key so collected
        # social_users mint entity links (T00: recon scope resolution needs
        # these links to exist); the SAME handle still clusters across
        # platforms via by_username grouping below (SYNC #30/#33 path).
        # platform_id follows each source's native key: threads/x key on the
        # handle (like SYNC #30), everyone else on platform_user_id. Dedupes
        # harmlessly with the primary loaders via clustering + link upsert.
        _SU_SOURCES = {"instagram", "telegram", "youtube", "strava",
                       "threads", "lemon8", "tiktok", "x", "bluesky"}
        for row in await conn.fetch(
            """
            SELECT platform, platform_user_id, username, display_name
            FROM social_users
            WHERE username IS NOT NULL AND username <> ''
            """
        ):
            src = row["platform"]
            if src not in _SU_SOURCES:
                continue
            pid = row["username"] if src in ("threads", "x") else row["platform_user_id"]
            if not pid:
                continue
            profiles.append(PlatformProfile(
                source=src, platform_id=str(pid),
                username=row["username"], name=row["display_name"],
            ))

    by_username: dict[str, list[PlatformProfile]] = {}
    no_username: list[PlatformProfile] = []
    for p in profiles:
        norm = normalize_username(p.username)
        if norm:
            by_username.setdefault(norm, []).append(p)
        else:
            no_username.append(p)

    return by_username, no_username


async def load_commit_emails() -> dict[str, list[str]]:
    """Returns {email: [github_platform_user_id, ...]}."""
    pool = get_collector_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT DISTINCT c.author_email, u.platform_user_id::text
            FROM github_commits c
            JOIN github_users u ON c.author_login = u.login
            WHERE c.author_email IS NOT NULL
              AND c.author_email NOT LIKE '%@users.noreply.github.com'
              AND c.author_email != ''
        """)
    result: dict[str, list[str]] = {}
    for r in rows:
        result.setdefault(r["author_email"].lower(), []).append(r["platform_user_id"])
    return result


async def load_profile_photo_hashes() -> dict[str, list[tuple[str, str]]]:
    """Returns {sha256: [(source, entity_id), ...]} for profile photos."""
    pool = get_collector_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT sha256, source, entity_id
            FROM media_items
            WHERE sha256 IS NOT NULL
              AND content_type IN ('profile_photo', 'avatar', 'profile_pic')
        """)
    result: dict[str, list[tuple[str, str]]] = {}
    for r in rows:
        if r["sha256"]:
            result.setdefault(r["sha256"], []).append((r["source"], r["entity_id"]))
    return result
