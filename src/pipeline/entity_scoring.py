"""Entity-resolver confidence/policy/Phase-1.5 split from entity_resolver.py (T05)."""
import logging


logger = logging.getLogger(__name__)


from src.pipeline.entity_loaders import (
    EntityCandidate,
    PlatformProfile,
    SignalMatch,
    normalize_username_strict,
)

# Linking-rework (identity link quality): classify the resolver's own signals by
# strength. STRONG signals are hard identifiers; VERIFIED ones are near-certain
# same-person on their own (a shared verified phone / email / commit email /
# identical profile photo). real_name_fuzzy is intentionally NOT strong — a shared
# name is weak and was the source of the "b"-telegram over-linking.
STRONG_SIGNAL_TYPES = {
    "username_exact", "whatsapp_phone", "commit_email",
    "email_match", "phone_match", "profile_photo_sha256", "media_face_match",
    # DETERMINISTIC Meta linking (Phase 1.5): a Threads handle IS the account's
    # Instagram handle, and Instagram handles are globally unique. So a same-
    # handle IG+Threads pair is the same real person by construction — even
    # when the handle is COMMON across many unrelated accounts on OTHER platforms.
    "instagram_threads_linked",
}
VERIFIED_SIGNAL_TYPES = {
    "whatsapp_phone", "commit_email", "email_match", "phone_match", "profile_photo_sha256",
    # instagram_threads_linked is Meta-guaranteed same-person on its own (an
    # Instagram handle is globally unique, and a Threads handle IS that same
    # handle) — treat it like a verified shared identifier.
    "instagram_threads_linked",
}

_CROSS_ENTITY_SIGNAL_CONFIDENCE = {
    "username_exact": 0.95,
    "whatsapp_phone": 0.98,
    "commit_email": 0.98,
    "email_match": 0.98,
    "phone_match": 0.98,
    "profile_photo_sha256": 0.95,
    "media_face_match": 0.90,
    "real_name_fuzzy": 0.65,
    # Highest confidence in this map — Meta guarantee is deterministic.
    "instagram_threads_linked": 0.99,
}



def compute_confidence(signals: list[SignalMatch]) -> tuple[float, int, bool]:
    """Return (normalized_confidence, independent_strong_count, is_confirmed).

    A link is auto-CONFIRMED when it rests on at least one genuinely STRONG
    signal — an EXACT match on a rare username, or a VERIFIED identifier (shared
    phone / email / commit email / identical profile photo). These are now gated
    to actually be strong: username_exact is only emitted for identical, non-common
    handles; a match that survives only after digit/punctuation stripping, a common
    handle, or a fuzzy name is WEAK (username_similar / real_name_fuzzy) and is NOT
    counted here — so those rest as *candidates* for human review rather than
    silently auto-confirming (e.g. "b", or "mike" vs "mike123"). Requiring TWO
    strong signals was too strict in practice (a rare exact handle across platforms
    is already trustworthy and is most entities' only evidence).
    """
    score = sum(s.confidence for s in signals)
    strong_types = {s.signal_type for s in signals if s.signal_type in STRONG_SIGNAL_TYPES}

    max_possible = 195.0
    normalized = min(score / max_possible, 1.0) if max_possible > 0 else 0.0
    is_confirmed = len(strong_types) >= 1
    return normalized, len(strong_types), is_confirmed


def _policy_group_key(
    profile: PlatformProfile,
    existing_links: dict[tuple[str, str], object],
) -> tuple[str, ...]:
    entity_id = existing_links.get((profile.source, profile.platform_id))
    if entity_id:
        return ("existing", str(entity_id))
    return ("new", profile.source, profile.platform_id)


def _cross_entity_confidence(signal: SignalMatch) -> float:
    if signal.signal_type in _CROSS_ENTITY_SIGNAL_CONFIDENCE:
        return _CROSS_ENTITY_SIGNAL_CONFIDENCE[signal.signal_type]
    try:
        raw = float(signal.confidence)
    except (TypeError, ValueError):
        return 0.55
    if raw > 1:
        raw = raw / 100.0
    return min(max(raw, 0.0), 1.0)


def _apply_no_auto_merge_policy(
    candidates: list[EntityCandidate],
    existing_links: dict[tuple[str, str], object],
) -> tuple[list[EntityCandidate], list[tuple[tuple[str, ...], tuple[str, ...], SignalMatch]], dict[str, int]]:
    """Split resolver clusters into persistence units without creating merges.

    Existing entity groups stay intact, because they reflect prior persisted
    state or human decisions. Newly discovered accounts become singleton
    entities. Evidence that would have joined two groups is emitted later as a
    cross-entity signal so Review can rank it without silently merging people.
    """
    split_candidates: list[EntityCandidate] = []
    cross_signals: list[tuple[tuple[str, ...], tuple[str, ...], SignalMatch]] = []
    stats = {"auto_merge_candidates_split": 0, "cross_entity_signals": 0}

    for candidate in candidates:
        if not candidate.profiles:
            continue
        groups: dict[tuple[str, ...], list[PlatformProfile]] = {}
        profile_groups: dict[tuple[str, str], tuple[str, ...]] = {}

        # DETERMINISTIC Instagram <-> Threads bypass of the no-auto-merge policy
        # (companion to Phase 1.5). Profiles named by an `instagram_threads_linked`
        # STRONG signal are the SAME real person by Meta guarantee (an Instagram
        # handle is globally unique, and a Threads handle IS that same handle).
        # Persist them under a SHARED policy group so the pair converges on ONE
        # entity, instead of getting split into two singletons + a cross-entity
        # signal like every other new multi-platform cluster. This is the ONLY
        # documented bypass — any OTHER same-cluster profile (e.g. a Telegram
        # bystander Phase 1 pulled in on username_exact) still gets the normal
        # per-profile split, so no adjacent platform gets free-ride-merged in.
        igth_bypass_profiles: set[tuple[str, str]] = set()
        for s in candidate.signals:
            if s.signal_type == "instagram_threads_linked":
                igth_bypass_profiles.add((s.source_platform, s.source_record_id))
                igth_bypass_profiles.add((s.target_platform, s.target_record_id))
        candidate_keys = {(p.source, p.platform_id) for p in candidate.profiles}
        igth_bypass_profiles = {
            k for k in igth_bypass_profiles
            if k in candidate_keys and k[0] in ("instagram", "threads")
        }
        shared_key: tuple[str, ...] | None = None
        if igth_bypass_profiles:
            # Reuse an existing entity_id if any bypass profile is already linked
            # (so persistence merges onto the existing entity rather than minting
            # a new UUID and orphaning the prior row).
            shared_existing_eid = None
            for src, pid in igth_bypass_profiles:
                eid = existing_links.get((src, pid))
                if eid:
                    shared_existing_eid = eid
                    break
            if shared_existing_eid is not None:
                shared_key = ("existing", str(shared_existing_eid))
            else:
                # Deterministic synthetic key from the sorted first member; the
                # "deterministic_igth" discriminator prevents collision with any
                # normal ("new", src, pid) or ("existing", uuid) key.
                first = sorted(igth_bypass_profiles)[0]
                shared_key = ("deterministic_igth", first[0], first[1])

        for profile in candidate.profiles:
            if (
                shared_key is not None
                and (profile.source, profile.platform_id) in igth_bypass_profiles
            ):
                key = shared_key
            else:
                key = _policy_group_key(profile, existing_links)
            groups.setdefault(key, []).append(profile)
            profile_groups[(profile.source, profile.platform_id)] = key

        if len(groups) > 1:
            stats["auto_merge_candidates_split"] += 1

        intra_signals: dict[tuple[str, ...], list[SignalMatch]] = {
            key: [] for key in groups
        }
        for signal in candidate.signals:
            source_key = profile_groups.get((signal.source_platform, signal.source_record_id))
            target_key = profile_groups.get((signal.target_platform, signal.target_record_id))
            if source_key and target_key and source_key == target_key:
                intra_signals[source_key].append(signal)
            elif source_key and target_key:
                cross_signals.append((source_key, target_key, signal))

        for key, profiles in groups.items():
            split_candidates.append(EntityCandidate(
                profiles=profiles,
                signals=intra_signals.get(key, []),
                merge_policy_key=key,
            ))

    stats["cross_entity_signals"] = len(cross_signals)
    return split_candidates, cross_signals, stats


def _phase15_merge_instagram_threads(
    profiles_by_username: dict[str, list[PlatformProfile]],
    entities: list[EntityCandidate],
    assigned: set[tuple[str, str]],
) -> int:
    """DETERMINISTIC Instagram <-> Threads auto-merge on shared handle.

    Meta guarantee: a Threads handle IS the account's Instagram handle, and
    Instagram handles are globally unique. So an Instagram profile and a
    Threads profile that share the SAME strict-normalized handle (case +
    punctuation only; digits KEPT, so "john" != "john123") are the same real
    person by construction. This holds EVEN WHEN the handle is "common" across
    many unrelated accounts on OTHER platforms (Telegram/X/etc.) — which is
    exactly the case Phase 1 skips because `len(group) > COMMON_USERNAME_ACCOUNTS`,
    and the failure mode this pass exists to correct.

    Iterates the LOOSE-normalized `profiles_by_username` bucket (the same key
    Phase 1 uses, so the common-handle groups Phase 1 skipped are re-covered
    here), then keys inside each bucket by strict-normalized handle. For every
    strict handle present on BOTH `instagram` AND `threads`, ensures those
    profiles land in the SAME EntityCandidate and carry an
    `instagram_threads_linked` STRONG signal — which auto-confirms the merge
    via compute_confidence (no change to compute_confidence's logic; a single
    STRONG signal already sets is_confirmed=True).

    Handles three in-memory states cleanly:
      (a) both profiles are already in the SAME EntityCandidate (Phase 1's
          non-common cluster) — add the link signal only if missing, no dup;
      (b) profiles are already in DIFFERENT EntityCandidates — fold those
          candidates into one (union of profiles + signals), keeping the
          `assigned` set consistent;
      (c) neither profile is assigned yet (Phase 1 skipped a common group,
          or the pair had no other same-strict-handle partner) — create a
          fresh EntityCandidate.

    The bypass is scoped to IG<->Threads ONLY. Any other same-cluster profile
    (e.g. a Telegram user Phase 1 pulled in on username_exact) keeps its normal
    treatment; the companion bypass inside `_apply_no_auto_merge_policy` also
    only unifies profiles named by an `instagram_threads_linked` signal, so no
    adjacent platform gets free-ride-merged in.

    Mutates `entities` and `assigned` in place. Returns the number of distinct
    strict-handle pairs merged (for logging / observability).
    """
    # Reverse map: which candidate holds each profile (O(1) lookup).
    profile_to_candidate: dict[tuple[str, str], EntityCandidate] = {}
    for cand in entities:
        for p in cand.profiles:
            profile_to_candidate[(p.source, p.platform_id)] = cand

    merged_pairs = 0
    # Iterate LOOSE groups — this is what `profiles_by_username` is keyed on
    # (`normalize_username` strips digits + punctuation), so common-handle
    # groups Phase 1 skipped are visible here. Inside each bucket, sub-group
    # by the STRICT handle so we only pair truly-identical handles.
    for _norm_user, group in profiles_by_username.items():
        by_strict: dict[str, dict[str, list[PlatformProfile]]] = {}
        for p in group:
            if p.source not in ("instagram", "threads"):
                continue
            strict = normalize_username_strict(p.username)
            if not strict:
                continue
            buckets = by_strict.setdefault(strict, {"instagram": [], "threads": []})
            buckets[p.source].append(p)

        for strict_handle, buckets in by_strict.items():
            ig_profiles = buckets["instagram"]
            th_profiles = buckets["threads"]
            if not ig_profiles or not th_profiles:
                continue

            all_here = ig_profiles + th_profiles

            # Collect any pre-existing candidates these profiles already sit in.
            existing_candidates: list[EntityCandidate] = []
            seen_cand_ids: set[int] = set()
            for p in all_here:
                c = profile_to_candidate.get((p.source, p.platform_id))
                if c is not None and id(c) not in seen_cand_ids:
                    existing_candidates.append(c)
                    seen_cand_ids.add(id(c))

            if existing_candidates:
                # (a) / (b): fold every existing candidate into the first one.
                target = existing_candidates[0]
                for other in existing_candidates[1:]:
                    target_keys = {(tp.source, tp.platform_id) for tp in target.profiles}
                    for op in other.profiles:
                        okey = (op.source, op.platform_id)
                        if okey not in target_keys:
                            target.profiles.append(op)
                            target_keys.add(okey)
                        profile_to_candidate[okey] = target
                    target.signals.extend(other.signals)
                    other.profiles.clear()
                    other.signals.clear()
            else:
                # (c): none assigned yet — create a fresh candidate.
                target = EntityCandidate(profiles=[])
                entities.append(target)

            # Merge any not-yet-in-target IG/Threads profiles and mark assigned.
            existing_keys = {(p.source, p.platform_id) for p in target.profiles}
            for p in all_here:
                key = (p.source, p.platform_id)
                if key not in existing_keys:
                    target.profiles.append(p)
                    existing_keys.add(key)
                    profile_to_candidate[key] = target
                assigned.add(key)

            # Emit `instagram_threads_linked` STRONG signals for every unique
            # (IG, Threads) pair inside the target, deduped so repeated runs
            # (or interactions with Phase 1's existing signals) don't stack up.
            existing_link_pairs = {
                (s.source_record_id, s.target_record_id)
                for s in target.signals
                if s.signal_type == "instagram_threads_linked"
            }
            ig_in_target = [p for p in target.profiles if p.source == "instagram"]
            th_in_target = [p for p in target.profiles if p.source == "threads"]
            for ig in ig_in_target:
                for th in th_in_target:
                    pair_key = (ig.platform_id, th.platform_id)
                    if pair_key in existing_link_pairs:
                        continue
                    target.signals.append(SignalMatch(
                        signal_type="instagram_threads_linked",
                        source_platform="instagram",
                        target_platform="threads",
                        source_record_id=ig.platform_id,
                        target_record_id=th.platform_id,
                        value=strict_handle,
                        # Raw score 50.0 — highest single-signal contribution in
                        # this resolver, reflecting the deterministic Meta
                        # guarantee. Normalized cross-entity confidence is 0.99
                        # via _CROSS_ENTITY_SIGNAL_CONFIDENCE.
                        confidence=50.0,
                    ))
                    existing_link_pairs.add(pair_key)

            merged_pairs += 1

    # Prune candidates emptied by (b)-folding so downstream phases don't
    # iterate ghosts.
    entities[:] = [e for e in entities if e.profiles]
    return merged_pairs
