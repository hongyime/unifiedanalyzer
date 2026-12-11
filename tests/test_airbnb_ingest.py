from src.pipeline.airbnb_ingest import match_hosts


def test_only_unique_multiword_host_names_match_existing_entities():
    hosts = [
        {"host_id": "h1", "display_name": "Alex Chen"},
        {"host_id": "h2", "display_name": "Alex"},
        {"host_id": "h3", "display_name": "Sam Lee"},
        {"host_id": "h4", "display_name": "Jo Park"},
    ]
    links = [
        {"entity_id": "e1", "platform_name": "alex chen"},
        {"entity_id": "e2", "platform_name": "Alex"},
        {"entity_id": "e3", "platform_name": "Sam Lee"},
        {"entity_id": "e4", "platform_name": "sam lee"},
        {"entity_id": "e5", "platform_name": "Jo Park"},
    ]

    assert match_hosts(hosts, links) == {"h1": "e1", "h4": "e5"}
