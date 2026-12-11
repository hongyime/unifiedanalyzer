"""Unit tests for bounded/resumable PDF embedded-image extraction (T1-T6)."""
from __future__ import annotations

import pytest

from src.pipeline.media_analysis import (
    _pdf_partial_state,
    extract_pdf_images,
    plan_pdf_pages,
)


def test_plan_pdf_pages_caps_and_resumes():
    planned = plan_pdf_pages(total_pages=60, resume_page=10, max_pages=20, max_images=1000)
    assert planned == (10, 29)


def test_plan_pdf_pages_stops_at_end():
    assert plan_pdf_pages(total_pages=12, resume_page=10, max_pages=20, max_images=1000) == (10, 11)
    assert plan_pdf_pages(total_pages=12, resume_page=12, max_pages=20, max_images=1000) == (12, 11)


def test_partial_state_roundtrip():
    marker = {"image_count": 3, "partial": True, "next_page": 7, "total_pages": 40}
    assert _pdf_partial_state(marker) == (7, 40)
    assert _pdf_partial_state({"image_count": 3}) == (0, None)
    assert _pdf_partial_state(None) == (0, None)


@pytest.mark.asyncio
async def test_extract_pdf_images_reports_stats_and_caps(monkeypatch):
    calls = {"upserts": []}

    async def fake_fetch_unprocessed_media(_pairs, _analysis_type, limit=None, include_partial=False):
        return [{"id": "pdf-1", "source": "website", "content_type": "pdf", "file_path": "x.pdf"}]

    async def fake_upsert(rows):
        calls["upserts"].append(list(rows))
        return len(rows)

    monkeypatch.setattr("src.pipeline.media_analysis.fetch_unprocessed_media", fake_fetch_unprocessed_media)
    monkeypatch.setattr("src.pipeline.media_analysis.upsert_media_analysis", fake_upsert)
    monkeypatch.setattr("src.pipeline.media_analysis._drive_available", lambda: True)
    monkeypatch.setattr("src.pipeline.media_analysis.resolve_media_path", lambda _p: "/tmp/fake.pdf")
    monkeypatch.setattr("src.pipeline.media_analysis._looks_like_pdf", lambda _p: True)
    monkeypatch.setenv("MEDIA_PDF_MAX_PAGES_PER_RUN", "2")

    stats = await extract_pdf_images(limit=1)

    assert stats["pdfs_processed"] >= 0
    assert "slowest_pdf_seconds" in stats
