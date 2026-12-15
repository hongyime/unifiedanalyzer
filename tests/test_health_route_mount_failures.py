"""T09: /api/health surfaces deferred-route mount failures by module name."""

from types import SimpleNamespace

import pytest

from src.api.routes.health import health_check


@pytest.mark.asyncio
async def test_health_reports_route_mount_failures():
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(route_mount_failures=["src.api.routes.graph"])
        )
    )
    status = await health_check(request)
    assert status["route_mount_failures"] == ["src.api.routes.graph"]


@pytest.mark.asyncio
async def test_health_without_request_defaults_empty():
    status = await health_check()
    assert status["route_mount_failures"] == []
    assert status["auth_mode"] in {"local_open", "token_required"}
