# SPDX-License-Identifier: AGPL-3.0-only
"""LANGUAGE-EXPANSION-01: the bucket-language extension contract is complete for every registered language.

A language registered in pviz_engine/saas_analyzer/analyzer/bucket_languages.py must also be known to every
application-level consumer. This test fails immediately (naming the missing registration) when a new language
is added to the engine registry without them, so a tenth language cannot be half-integrated.
"""
from __future__ import annotations

import importlib
import sys
import typing

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _registered():
    from analyzer.bucket_languages import registered

    return registered()


def test_the_registered_bucket_languages():
    # csharp / php: LANGUAGE-EXPANSION-01; cpp / swift / scala: 2026-12-02 (tree-sitter structural)
    assert [b.canonical for b in _registered()] == ["csharp", "php", "cpp", "swift", "scala"]


@pytest.mark.parametrize("canonical", ["csharp", "php", "cpp", "swift", "scala"])
def test_every_registration_point_knows_the_language(canonical):
    from analyzer import language_registry as lr
    from analyzer.bucket_languages import by_canonical, resolve
    from analyzer.helper_resolution import HELPER_SPECS

    b = by_canonical()[canonical]
    missing = []
    # engine
    if canonical not in lr.CANONICAL_LANGUAGES or lr.CANONICAL_TO_FAMILY.get(canonical) != b.family:
        missing.append("language_registry (canonical / family)")
    exts = lr.extensions_for(canonical)
    for target, label in ((b.runner, "bucket runner"), (b.probe, "engine probe")):
        try:
            assert callable(resolve(target))
        except Exception:
            missing.append(label)
    if b.helper and b.helper not in HELPER_SPECS:
        missing.append("helper_resolution.HELPER_SPECS")
    # application
    from services.analysis_scope import LANGUAGE_EXTENSIONS
    from services.repo_scan import SUPPORTED_EXTENSIONS
    from services.usage_policy import LANGUAGE_CAP_DEFAULTS
    from services import validation
    from schemas.slices import FrameworkLanguage

    if set(LANGUAGE_EXTENSIONS.get(canonical, ())) != set(exts):
        missing.append("services.analysis_scope.LANGUAGE_EXTENSIONS")
    if not set(exts) <= set(SUPPORTED_EXTENSIONS):
        missing.append("services.repo_scan.SUPPORTED_EXTENSIONS")
    if canonical not in LANGUAGE_CAP_DEFAULTS:
        missing.append("services.usage_policy.LANGUAGE_CAP_DEFAULTS")
    if canonical not in validation._LANG_EXTS or not set(exts) <= set(validation._CODE_EXTS):
        missing.append("services.validation language maps")
    if canonical not in typing.get_args(FrameworkLanguage):
        missing.append("schemas.slices.FrameworkLanguage")
    assert not missing, f"{canonical}: missing registration in {missing}"


def test_new_languages_start_at_the_conservative_cap_and_stay_configurable(monkeypatch):
    from services.usage_policy import language_caps

    caps = language_caps({}, fallback_max_sloc=150_000)
    assert caps.enabled is False                                   # Policy E stays off by default
    assert caps.by_language["csharp"] == 150_000 and caps.by_language["php"] == 150_000
    caps = language_caps({"PVIZ_QUOTA_MAX_SLOC_CSHARP": "90000", "PVIZ_QUOTA_MAX_SLOC_PHP": "120000"},
                         fallback_max_sloc=150_000)
    assert caps.by_language["csharp"] == 90_000 and caps.by_language["php"] == 120_000


def test_scope_sloc_counts_php_hash_comments_but_not_attributes(tmp_path):
    from services.repo_scan import _count_file_sloc

    f = tmp_path / "a.php"
    f.write_text("<?php\n# a comment\n#[Attr]\nclass A {}\n// another\n/* block\n */\n$x = 1;\n")
    assert _count_file_sloc(f) == 4          # <?php, #[Attr], class A {}, $x = 1;
    g = tmp_path / "a.cs"
    g.write_text("// c\nnamespace N;\n/* b\n b */\nclass C { }\n")
    assert _count_file_sloc(g) == 2
