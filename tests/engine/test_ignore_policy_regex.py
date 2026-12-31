# SPDX-License-Identifier: AGPL-3.0-only
"""A hostile .gitignore must not be able to stall the analysis worker (found in the 2026-12 security review).

Before: every `*` became `[^/]*` and consecutive wildcards were never combined, so a pattern such as
`*a*a*a*a*a*a*a*a*b` took a number of steps exponential in its wildcards against a long file name (25 characters of
pattern and a 40 character name: more than 12 seconds), and the pre-scan runs in the worker that holds credentials.

Now a `*` that is followed by a literal run and another wildcard is matched by a lookahead for the first occurrence of
the run, which is the same language without backtracking into the star. These tests hold that claim two ways: the new
builder and the old one (copied below from the version before the change) agree on every random small case, and the
hostile patterns finish at once.
"""
from __future__ import annotations

import random
import re
import time
from typing import List, Optional, Tuple

import pytest

_MAX_PATTERN_LEN = 300


# ---- the matcher as it was before the change (verbatim, apart from the name and the swallowed() trace call) ----
def _reference_pattern_regex(pattern: str) -> Optional[Tuple[re.Pattern, bool, bool]]:
    """One .gitignore line -> (regex over the path relative to the .gitignore's directory, negated,
    directories only), or None for a blank / comment / unusable line."""
    line = pattern.rstrip("\n").rstrip("\r")
    if not line or line.startswith("#") or len(line) > _MAX_PATTERN_LEN:
        return None
    # trailing spaces are ignored unless escaped
    while line.endswith(" ") and not line.endswith("\\ "):
        line = line[:-1]
    negated = line.startswith("!")
    if negated:
        line = line[1:]
    if line.startswith("\\") and len(line) > 1 and line[1] in "#!":
        line = line[1:]
    dir_only = line.endswith("/")
    if dir_only:
        line = line.rstrip("/")
    if not line:
        return None
    anchored = line.startswith("/") or "/" in line
    line = line.lstrip("/")
    out: List[str] = []
    i = 0
    while i < len(line):
        c = line[i]
        if c == "*":
            if line[i:i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if line[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = line.find("]", i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = line[i + 1:j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j
        elif c == "\\" and i + 1 < len(line):
            out.append(re.escape(line[i + 1]))
            i += 1
        else:
            out.append(re.escape(c))
        i += 1
    body = "".join(out)
    prefix = "" if anchored else "(?:.*/)?"
    try:
        # the pattern names the path itself or one of its parent directories
        return re.compile(f"^{prefix}{body}(?P<below>/.*)?$"), negated, dir_only
    except re.error as _exc:
        return None


# ---- the tests --------------------------------------------------------------------------------------------------

def _new():
    from analyzer.ignore_policy import _pattern_regex
    return _pattern_regex


_PIECES = ["a", "b", "*", "*", "**", "**/", "?", "/", "[ab]", "[!a]", "[a/]", "[^b]", "ab", "*a", "a*", "*/"]


def _random_pattern(rng: random.Random) -> str:
    return "".join(rng.choice(_PIECES) for _ in range(rng.randint(1, 6)))


def _random_name(rng: random.Random) -> str:
    return "".join(rng.choice("ab/") for _ in range(rng.randint(0, 9)))


def test_new_matcher_agrees_with_the_old_one_on_random_small_cases():
    rng = random.Random(20261230)
    new = _new()
    compared = 0
    for _ in range(8000):
        pat = _random_pattern(rng)
        old_rule, new_rule = _reference_pattern_regex(pat), new(pat)
        if old_rule is None or new_rule is None:
            assert (old_rule is None) == (new_rule is None), pat
            continue
        assert old_rule[1:] == new_rule[1:], pat                    # negated, directories-only
        for _ in range(25):
            name = _random_name(rng)
            mo, mn = old_rule[0].match(name), new_rule[0].match(name)
            assert (mo is None) == (mn is None), (pat, name)
            if mo is not None:                                       # the only thing callers read from the match
                assert bool(mo.group("below")) == bool(mn.group("below")), (pat, name)
            compared += 1
    assert compared > 150_000


@pytest.mark.parametrize("pattern,name,expected", [
    ("*a*b", "xaxb", True), ("*a*b", "xbxa", False), ("a*b*c", "a/b/c", False), ("a*b*c", "aXbYc", True),
    ("*.min.js", "dir/x.min.js", True), ("**a**b", "x/a/y/b", True), ("*a**b", "xa/y/b", True),
    ("a**b*c", "axxb/c", False), ("*a/b*c", "aa/bxc", True), ("*a/b*c", "a/ba/bxc", False),
])
def test_known_cases(pattern, name, expected):
    rule = _new()(pattern)
    assert (rule[0].match(name) is not None) is expected
    ref = _reference_pattern_regex(pattern)
    assert (ref[0].match(name) is not None) is expected


def test_consecutive_stars_are_one_star_and_wildcards_are_capped():
    new = _new()
    assert new("a***b")[0].pattern == new("a**b")[0].pattern          # `**` then `*` is `**`
    assert new("a****b")[0].pattern == new("a**b")[0].pattern
    assert new("a**b*c")[0].pattern != new("a*b*c")[0].pattern       # separated wildcards stay
    assert new("*a" * 9 + "b") is None                               # more wildcards than any real pattern has
    assert new("*a" * 8 + "b") is not None


def test_patterns_with_too_many_wildcards_are_dropped_not_matched():
    for pattern in ("*a" * 12 + "b", "*a" * 8 + "*b", "**a" * 9 + "b"):        # the reported shape and bigger
        assert _new()(pattern) is None


@pytest.mark.parametrize("pattern", [
    "*a" * 8 + "b",                     # the largest allowed pattern of the reported shape
    "**a" * 6 + "**b",
    "*a**a*a**a*a*b",
    "a*" * 8 + "b",
    "?a*" * 5 + "[ab]*b",
])
def test_hostile_patterns_finish_at_once_on_long_names(pattern):
    rule = _new()(pattern)
    for name in ("a" * 250, "d/" * 40 + "a" * 120, ("ab" * 60) + "/" + "a" * 100):
        t = time.perf_counter()
        rule[0].match(name)
        assert time.perf_counter() - t < 0.2, (pattern, name[:20])


def test_a_hostile_gitignore_file_is_read_and_applied_quickly():
    from analyzer.ignore_policy import _GitIgnoreFile
    text = "\n".join(["*a" * k + "b" for k in range(2, 9)] * 200)       # 1400 lines, the worst shape
    t = time.perf_counter()
    gi = _GitIgnoreFile("", text)
    for name in ("a" * 250, "x/" + "a" * 200, "a" * 100 + "/" + "a" * 100):
        gi.verdict(name, False)
    assert time.perf_counter() - t < 3.0
