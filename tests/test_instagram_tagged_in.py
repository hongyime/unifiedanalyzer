from src.pipeline.instagram_tagged_in import build_tagged_in_rows, partition_tagged_rows


def test_build_tagged_in_rows_dedupes_and_skips_unresolved_or_self():
    rows = [
        {"tagger_user_id": "t1", "tagged_user_id": "g1", "platform_post_id": "p1", "tagger_username": "tag", "tagged_username": "got", "shortcode": "abc"},
        {"tagger_user_id": "t1", "tagged_user_id": "g1", "platform_post_id": "p1", "tagger_username": "tag", "tagged_username": "got", "shortcode": "abc"},
        {"tagger_user_id": "t2", "tagged_user_id": "g1", "platform_post_id": "p2", "tagger_username": "x", "tagged_username": "got", "shortcode": "def"},
        {"tagger_user_id": "g1", "tagged_user_id": "g1", "platform_post_id": "p3", "tagger_username": "got", "tagged_username": "got", "shortcode": "ghi"},
        {"tagger_user_id": "", "tagged_user_id": "g1", "platform_post_id": "p4", "tagger_username": "", "tagged_username": "got", "shortcode": "jkl"},
    ]
    entities = {"t1": "e-tag", "g1": "e-got", "t2": "e-other"}

    built = build_tagged_in_rows(rows, entities)

    assert len(built) == 2
    assert built[0][:3] == ("e-tag", "e-got", "tagged_in")
    assert built[1][:3] == ("e-other", "e-got", "tagged_in")


def test_partition_parks_unresolved_candidates_but_drops_never_candidates():
    rows = [
        {"tagger_user_id": "t1", "tagged_user_id": "g1", "platform_post_id": "p1"},
        {"tagger_user_id": "t9", "tagged_user_id": "g1", "platform_post_id": "p2"},
        {"tagger_user_id": "", "tagged_user_id": "g1", "platform_post_id": "p3"},
        {"tagger_user_id": "g1", "tagged_user_id": "g1", "platform_post_id": "p4"},
    ]
    entities = {"t1": "e-tag", "g1": "e-got"}

    resolved, pending = partition_tagged_rows(rows, entities)

    assert [r["platform_post_id"] for r in resolved] == ["p1"]
    assert [r["platform_post_id"] for r in pending] == ["p2"]
