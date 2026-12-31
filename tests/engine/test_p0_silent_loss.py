# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 0 (silent loss): engine patches 0114 and 0115.

0114: a tsconfig.json with a comment was discarded (the comment expression was written in verbose layout but
compiled without re.VERBOSE, so json.loads failed and the loader returned None); its path aliases were lost
with no record. The loader now strips comments and trailing commas outside JSON strings only.

0115: the Python source walker tested every part of the ABSOLUTE path against EXCLUDE_DIRS, so a repository
checked out below a directory named build/, dist/, env/ or venv/ yielded no Python file.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ANALYZER = os.environ.get("PVIZ_ENGINE_ANALYZER_DIR", "/app/pviz_engine/saas_analyzer")


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


# ------------------------------------------------------------------ 0114

COMMENTED_TSCONFIG = """{
  // Visit https://aka.ms/tsconfig to read more about this file
  "compilerOptions": {
    /* Modules
       (block comment over two lines) */
    "baseUrl": ".",                 // trailing line comment
    "paths": {
      "@/*": ["./src/*"],
      "~lib/*": ["lib/**/*"],
    },
  },
  "include": ["src/**/*", "https://example.invalid//x", "a,]b"],
}
"""


def _write(tmp_path: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    p = tmp_path / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding=encoding)
    return p


def test_tsconfig_with_comments_and_trailing_commas_is_loaded(tmp_path):
    from analyzer.ts import tsconfig_paths as t
    data = t._load_json_loose(_write(tmp_path, "tsconfig.json", COMMENTED_TSCONFIG))
    assert data == {
        "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./src/*"], "~lib/*": ["lib/**/*"]}},
        "include": ["src/**/*", "https://example.invalid//x", "a,]b"],
    }


def test_comment_markers_inside_strings_are_kept(tmp_path):
    """"src/**/*" ends in "*/" and "@/*" holds "/*": neither starts or ends a comment."""
    from analyzer.ts import tsconfig_paths as t
    text = '{"k": "q\\"//not a comment\\"", /* c */ "z": "/* not */", "g": ["src/**/*", "@/*"]}'
    assert t._load_json_loose(_write(tmp_path, "a.json", text)) == {
        "k": 'q"//not a comment"', "z": "/* not */", "g": ["src/**/*", "@/*"]}


def test_plain_json_is_unchanged_and_bom_is_accepted(tmp_path):
    from analyzer.ts import tsconfig_paths as t
    plain = '{"compilerOptions":{"paths":{"@/*":["./src/*"]}},"include":["src/**/*"]}'
    expected = {"compilerOptions": {"paths": {"@/*": ["./src/*"]}}, "include": ["src/**/*"]}
    assert t._load_json_loose(_write(tmp_path, "plain.json", plain)) == expected
    assert t._load_json_loose(_write(tmp_path, "bom.json", plain, encoding="utf-8-sig")) == expected


def test_invalid_json_is_still_none(tmp_path):
    from analyzer.ts import tsconfig_paths as t
    assert t._load_json_loose(_write(tmp_path, "broken.json", '{"a": ')) is None


def test_aliases_of_a_commented_tsconfig_expand(tmp_path):
    """The lost aliases, end to end through the path map (before 0114: no path map at all)."""
    from analyzer.ts import tsconfig_paths as t
    _write(tmp_path, "tsconfig.json", COMMENTED_TSCONFIG)
    pm = t._load_tsconfig_paths_from_file(repo_root=tmp_path, tsconfig_path=tmp_path / "tsconfig.json")
    assert pm is not None and pm.paths == {"@/*": ["src/*"], "~lib/*": ["lib/**/*"]}  # "./" normalized away
    assert t.expand_ts_paths(pm=pm, spec="@/components/Button") == ["src/components/Button"]


# ------------------------------------------------------------------ 0115

REPO_FILES = ("pkg/__init__.py", "pkg/a.py", "top.py", "env.py",
              "build/gen.py", "sub/venv/x.py", "sub/dist/y.py", "node_modules/m/z.py")


@pytest.mark.parametrize("ancestor", ["build", "dist", "env", "venv"])
def test_checkout_below_an_excluded_directory_name_is_scanned(tmp_path, ancestor):
    from analyzer.fs import iter_source_files
    repo = tmp_path / ancestor / "job1" / "repo"
    for rel in REPO_FILES:
        _write(repo, rel, "x = 1\n")
    found = sorted(p.relative_to(repo.resolve()).as_posix() for p in iter_source_files(repo))
    # tool directories INSIDE the repository (venv, node_modules) are still left out. `build` and `dist`
    # are no longer skipped by name (Phase 5 item 3: the single ignore policy leaves them to .gitignore).
    assert found == ["build/gen.py", "env.py", "pkg/__init__.py", "pkg/a.py", "sub/dist/y.py", "top.py"]
