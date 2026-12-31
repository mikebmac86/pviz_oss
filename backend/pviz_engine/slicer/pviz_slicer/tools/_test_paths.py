# SPDX-License-Identifier: AGPL-3.0-only
"""Test / fixture path classification shared by slice tools (PVIZ-230, PASS-88).

Directory markers ("/tests/", "/spec/", "/fixtures/", ...) are matched against
"/" + the normalized repo-relative path, so a repository-root ``tests/`` (or
``spec/``) directory is test content exactly like a nested ``app/tests/``.
Markers are anchored at a path-segment boundary on the left, so lookalike
directories ("contests/", "latest/", "attests/") never match.

PVIZ-261 (campaign PVIZ-FRAMEWORK-20261020, pass F09): filename conventions
are matched against the last path segment only -- Go ``*_test.go``, pytest
``test_*.py`` / ``*_test.py`` -- and Jest's ``__tests__/`` directory is a
directory marker. Lookalike names ("contest.go", "attest_x.py",
"latest.py", "testing.py", "my__tests__x/") never match.
"""

from __future__ import annotations

from typing import Any


TEST_MARKERS = (
    # Generic
    "/test/",
    "/tests/",
    ".test.",
    ".integrationtest.",
    ".integrationTest.",
    ".stest.",
    # RSpec / Ruby
    "/spec/",
    "_spec.",
    # Jest / Vitest
    ".spec.",
    # Kotlin / JVM multi-platform source sets
    "/commontest/",
    "/jvmtest/",
    "/androidtest/",
    "/iostest/",
    "/jstest/",
    "/nativetest/",
    "/desktoptest/",
    "/wasmjstest/",
    # PVIZ-261: Jest / Vitest __tests__ directories
    "/__tests__/",
)

# PVIZ-261: (prefix, suffix) rules on the file name (last path segment,
# lower-cased); a rule matches when the name starts with prefix and ends with
# suffix and is longer than both together (so "test_.py" is not a test file).
TEST_FILENAME_RULES = (
    ("", "_test.go"),      # Go: package-local tests beside the code
    ("test_", ".py"),      # pytest default python_files
    ("", "_test.py"),      # pytest default python_files
    # 2026-12-03: C / C++ tests beside the code (GoogleTest's `db_test.cc`, Chromium's `x_unittest.cc`); without
    # them no test of such a repository was a test, and nothing could be mapped to its tests
    ("", "_test.cc"), ("", "_test.cpp"), ("", "_test.cxx"), ("", "_test.c"),
    ("", "_unittest.cc"), ("", "_unittest.cpp"),
)

FIXTURE_MARKERS = (
    "/fixture/",
    "/fixtures/",
    ".fixture.",
    "/componentfixtures/",
    "/componentFixtures/",
    # Rails / RSpec fixtures
    "spec/fixtures/",
    "test/fixtures/",
)


def norm_path(value: Any) -> str:
    return str(value or "").replace("\\", "/")


def _anchored(path: Any) -> str:
    p = norm_path(path).lower()
    return p if p.startswith("/") else "/" + p


def is_test_filename(path: Any) -> bool:
    """PVIZ-261: the file name alone follows a language test convention."""
    name = _anchored(path).rsplit("/", 1)[-1]
    return any(name.startswith(pre) and name.endswith(suf) and len(name) > len(pre) + len(suf)
               for pre, suf in TEST_FILENAME_RULES)


def is_test_path(path: Any) -> bool:
    p = _anchored(path)
    return any(marker.lower() in p for marker in TEST_MARKERS) or is_test_filename(p)


def is_fixture_path(path: Any) -> bool:
    p = _anchored(path)
    return any(marker.lower() in p for marker in FIXTURE_MARKERS)
