"""contact_extraction streams linked-account content instead of loading it all.

Regression 2026-12-08: every telegram message was fetched into Python and
the 1.5 GB scheduler was OOM-killed in this phase.
"""
import inspect

import src.pipeline.contact_extraction as ce


def test_content_sources_are_streamed_and_filtered():
    src = inspect.getsource(ce.extract_contacts)
    assert "conn.cursor(" in src
    assert "q.pid = ANY($1::text[])" in src
    assert "entity_texts" not in src
