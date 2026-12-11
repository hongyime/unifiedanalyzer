from src.pipeline.timeline_builder import PLATFORM_QUERIES


def test_strava_segment_efforts_are_timeline_events():
    segment_queries = [q for q in PLATFORM_QUERIES if q.get("event_type") == "segment_effort"]
    assert segment_queries
    query = segment_queries[0]["query"]
    assert segment_queries[0]["source"] == "strava"
    assert "strava_segment_efforts" in query
    assert "strava_segments" in query
    assert "strava_activities" in query
