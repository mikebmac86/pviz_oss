# SPDX-License-Identifier: AGPL-3.0-only
"""http://localhost:3000 is trusted outside production only (2026-12 security review: it was in the production
allowlist, for both the cross-site check and CORS with credentials)."""
from __future__ import annotations

import pytest

from services.origin_check import _allowed_origins, PUBLIC_ORIGINS


@pytest.mark.parametrize("environ", [{}, {"PVIZ_DEPLOYMENT_ENV": "production"}, {"PVIZ_DEPLOYMENT_ENV": " PRODUCTION "}])
def test_production_trusts_only_the_public_origins_and_its_own_front_end(environ):
    got = _allowed_origins({**environ, "PVIZ_APP_FRONT_URL": "https://pvizgenerator.com/"})
    assert got == PUBLIC_ORIGINS
    assert not [o for o in got if "localhost" in o or "127.0.0.1" in o]


def test_production_adds_a_configured_front_end_origin():
    got = _allowed_origins({"PVIZ_APP_FRONT_URL": "https://front.example.test/some/path"})
    assert got == PUBLIC_ORIGINS + ("https://front.example.test",)


@pytest.mark.parametrize("env", ["development", "test", "staging"])
def test_other_environments_keep_the_local_origins(env):
    got = _allowed_origins({"PVIZ_DEPLOYMENT_ENV": env})
    assert "http://localhost:3000" in got and "http://127.0.0.1:3000" in got
    assert set(PUBLIC_ORIGINS) <= set(got)


def test_the_running_process_agrees_with_its_environment():
    import os
    from services import origin_check
    assert origin_check.ALLOWED_ORIGINS == _allowed_origins(os.environ)
