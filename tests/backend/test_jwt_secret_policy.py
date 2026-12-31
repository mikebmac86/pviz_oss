# SPDX-License-Identifier: AGPL-3.0-only
"""Production refuses a short or sample JWT signing secret (2026-12 security review: it was only checked for being
non-empty, and the repository contains well-known sample secrets). Other environments keep their sample values."""
from __future__ import annotations

import pytest

from security import MIN_JWT_SECRET_BYTES, jwt_secret_problem

GOOD = "9f3c1a7e5b2d48c6a0e1f7d3b5a9c2e4" * 2          # 64 random-looking characters


@pytest.mark.parametrize("environ", [{}, {"PVIZ_DEPLOYMENT_ENV": "production"}, {"PVIZ_DEPLOYMENT_ENV": " Production "}])
def test_production_accepts_a_long_random_secret(environ):
    assert jwt_secret_problem(GOOD, environ) is None


@pytest.mark.parametrize("environ", [{}, {"PVIZ_DEPLOYMENT_ENV": "production"}])
@pytest.mark.parametrize("secret", ["x", "short-secret", "a" * (MIN_JWT_SECRET_BYTES - 1)])
def test_production_refuses_a_short_secret(environ, secret):
    assert "shorter than" in (jwt_secret_problem(secret, environ) or "")


@pytest.mark.parametrize("secret", [
    "CHANGE_ME_TO_A_RANDOM_SECRET" + "0" * 20,
    "pviz-local-dev-only-jwt-secret-not-for-production",
    "test-only-jwt-secret-not-for-production-000000000000",
    "my-example-secret-value-that-is-long-enough-12345",
])
def test_production_refuses_a_sample_secret_even_when_long(secret):
    assert "sample" in (jwt_secret_problem(secret, {}) or "")


@pytest.mark.parametrize("env", ["development", "test", "staging"])
def test_other_environments_keep_their_sample_and_short_secrets(env):
    assert jwt_secret_problem("x", {"PVIZ_DEPLOYMENT_ENV": env}) is None
    assert jwt_secret_problem("pviz-local-dev-only-jwt-secret-not-for-production", {"PVIZ_DEPLOYMENT_ENV": env}) is None


def test_the_secret_in_use_by_the_test_environment_passes_where_it_runs():
    import os
    import security
    assert jwt_secret_problem(security.SECRET_KEY, os.environ) is None
