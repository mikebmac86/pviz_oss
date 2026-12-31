# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/structural/metrics.py
"""Per-file line metrics for structural bucket languages (fork patch 0043): one comment-aware
counter parameterized by comment syntax, instead of a copy per language."""

from __future__ import annotations

from typing import Optional, Sequence, Tuple


def line_metrics(
    text: str,
    *,
    line_comments: Sequence[str] = ("//",),
    block_comment: Optional[Tuple[str, str]] = ("/*", "*/"),
) -> Tuple[int, int, int, int, float]:
    """(loc, sloc, comment_lines, blank_lines, comment_pct as a fraction) of `text`.

    sloc counts lines with any code outside comments; comment_lines counts lines that carry a
    comment and no code; blank_lines are whitespace-only. String literals are not tracked
    (the same approximation as the other languages' counters)."""
    loc = sloc = comment = blank = 0
    in_block = False
    bopen, bclose = block_comment if block_comment else (None, None)
    for raw in text.splitlines():
        loc += 1
        if not raw.strip():
            blank += 1
            continue
        i, n = 0, len(raw)
        code_chars = []
        saw_comment = False
        while i < n:
            if in_block:
                saw_comment = True
                j = raw.find(bclose, i)
                if j < 0:
                    i = n
                    break
                in_block = False
                i = j + len(bclose)
                continue
            if bopen and raw.startswith(bopen, i):
                saw_comment = True
                in_block = True
                i += len(bopen)
                continue
            if any(raw.startswith(lc, i) for lc in line_comments):
                saw_comment = True
                break
            code_chars.append(raw[i])
            i += 1
        if "".join(code_chars).strip():
            sloc += 1
        elif saw_comment:
            comment += 1
        else:
            blank += 1
    pct = (comment / loc) if loc else 0.0  # a fraction, like the other languages
    return loc, sloc, comment, blank, pct
