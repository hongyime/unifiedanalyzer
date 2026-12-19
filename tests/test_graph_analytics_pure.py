from src.pipeline.graph_analytics import _with_graph_analytics


def test_graph_analytics_replaces_only_owned_metadata():
    result = _with_graph_analytics(
        {"keep": "value", "community_id": "old", "graph_analytics": {"degree": 1}},
        {"degree": 2},
        None,
    )
    assert result == {"keep": "value", "graph_analytics": {"degree": 2}}
