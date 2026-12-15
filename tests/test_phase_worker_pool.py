"""T07: sync phase callables offload to a thread; RSS helpers behave."""

import threading

import pytest

from src.pipeline.incremental_runner import _call_phase, _rss_cap_mb, _rss_mb


@pytest.mark.asyncio
async def test_sync_phase_offloads_to_worker_thread(monkeypatch):
    monkeypatch.setenv("PHASE_WORKER_POOL", "1")
    main_tid = threading.get_ident()
    seen = {}

    def sync_phase():
        seen["tid"] = threading.get_ident()
        return {"done": True}

    result = await _call_phase(sync_phase, offload=True)
    assert result == {"done": True}
    assert seen["tid"] != main_tid


@pytest.mark.asyncio
async def test_sync_phase_stays_inline_when_pool_disabled(monkeypatch):
    monkeypatch.setenv("PHASE_WORKER_POOL", "0")
    main_tid = threading.get_ident()
    seen = {}

    def sync_phase():
        seen["tid"] = threading.get_ident()
        return 1

    assert await _call_phase(sync_phase, offload=True) == 1
    assert seen["tid"] == main_tid


@pytest.mark.asyncio
async def test_async_phase_runs_normally_with_offload_flag(monkeypatch):
    monkeypatch.setenv("PHASE_WORKER_POOL", "1")

    async def async_phase():
        return {"ok": 1}

    assert await _call_phase(async_phase, offload=True) == {"ok": 1}


def test_rss_helpers(monkeypatch):
    rss = _rss_mb()
    assert rss is None or rss > 0
    monkeypatch.setenv("PHASE_RSS_CAP_MB", "512")
    assert _rss_cap_mb() == 512
    monkeypatch.setenv("PHASE_RSS_CAP_MB", "junk")
    assert _rss_cap_mb() == 0
