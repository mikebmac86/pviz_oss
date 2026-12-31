# SPDX-License-Identifier: AGPL-3.0-only
"""The OAuth start and callback routes are rate limited (2026-12 security review: they were the only unauthenticated
routes that spend provider calls and a worker thread without a limit)."""
from __future__ import annotations

import pytest

from main import app
from services.rate_limit import RouteRateLimiter

OAUTH_PATHS = ["/auth/github", "/auth/github/callback", "/auth/google", "/auth/google/callback"]


def _limiters(path):
    from helpers import api_routes        # FastAPI >= 0.116 keeps an included router as one entry of app.routes
    for route in api_routes(app):
        if route.path == path and "GET" in route.methods:
            return [d.call for d in route.dependant.dependencies if isinstance(d.call, RouteRateLimiter)]
    raise AssertionError(f"no GET route {path}")


@pytest.mark.parametrize("path", OAUTH_PATHS)
def test_each_oauth_route_has_a_rate_limiter(path):
    limiters = _limiters(path)
    assert limiters, f"{path} has no RouteRateLimiter"
    assert all(lim.fail_open for lim in limiters)          # a store outage must not stop sign-in


def test_the_default_limits_are_per_minute_and_per_hour():
    # the test environment overrides the limit (tests/backend-test.envfile); the production default is read from the
    # source, so check the default through the helper that builds it
    from services.rate_limit import _parse_limits
    assert _parse_limits("30/60,120/3600") == [(30, 60), (120, 3600)]
    from api import auth
    assert any("PVIZ_OAUTH_RATE_LIMIT" in line and "30/60,120/3600" in line
               for line in open(auth.__file__, encoding="utf-8").read().splitlines())


@pytest.mark.parametrize("path", OAUTH_PATHS)
def test_the_limiter_is_configured_with_a_positive_limit_and_window(path):
    for lim in _limiters(path):
        assert lim.times >= 1 and lim.milliseconds >= 1000
