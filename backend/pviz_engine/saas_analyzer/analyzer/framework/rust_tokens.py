# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_tokens.py
"""
Bounded token scans of Rust source text (campaign PVIZ-FRAMEWORK-20261020,
pass F08, FW-28).

rustparser_cli emits no macro bodies (`routes![..]`, `view! {..}`,
`rsx! {..}`, `html! {..}`) and only flattened text for tuple arguments
(`(a, b).chain()`), and no item spans. These helpers read the
comment-stripped file text around a position the parser DID report (a call's
`pos`, an item's name) and never expand a macro: they find the matching
delimiter of one group and split it at top-level commas. Strings, raw
strings and char literals are skipped (a lifetime `'a` is not a char
literal). Every consumer marks what it derives from these scans with its
own PARTIAL / scan status.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

_OPEN = {"(": ")", "[": "]", "{": "}"}
_CLOSE = {")", "]", "}"}
_RAW = re.compile(r'r(#*)"')


def strip_comments(text: str) -> str:
    """Blank `//` and (nested) `/* */` comments outside string / char
    literals, keeping every offset and newline (a URL `"https://x"` inside a
    string is NOT a comment)."""
    out = list(text)
    i = 0
    n = len(text)
    while i < n:
        j = _skip_literal(text, i)
        if j != i:
            i = j
            continue
        if text.startswith("//", i):
            k = text.find("\n", i)
            k = n if k < 0 else k
            for x in range(i, k):
                out[x] = " "
            i = k
            continue
        if text.startswith("/*", i):
            depth, k = 0, i
            while k < n:
                if text.startswith("/*", k):
                    depth += 1
                    k += 2
                    continue
                if text.startswith("*/", k):
                    depth -= 1
                    k += 2
                    if depth == 0:
                        break
                    continue
                k += 1
            for x in range(i, min(k, n)):
                if out[x] != "\n":
                    out[x] = " "
            i = k
            continue
        i += 1
    return "".join(out)


def string_spans(text: str) -> List[Tuple[int, int]]:
    """(start, end) of every string / raw string literal of comment-stripped `text`, in order. A macro name
    found by a text scan inside one of them is data, not an invocation."""
    out: List[Tuple[int, int]] = []
    i, n = 0, len(text)
    while i < n:
        j = _skip_literal(text, i)
        if j != i:
            if text[i] != "'":
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


def _skip_literal(text: str, i: int) -> int:
    """Index after the string / raw string / char literal starting at `i`,
    or `i` when none starts there."""
    ch = text[i]
    if ch == "r" or (ch == "b" and text[i + 1:i + 2] == "r"):
        j = i + (2 if ch == "b" else 1)
        m = _RAW.match(text, j - 1)
        if m and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_")):
            end = text.find('"' + m.group(1), m.end())
            return len(text) if end < 0 else end + 1 + len(m.group(1))
        return i
    if ch == '"':
        j = i + 1
        while j < len(text):
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == '"':
                return j + 1
            j += 1
        return len(text)
    if ch == "'":
        # char literal 'x' / '\n' / '\u{1F600}'; a lifetime has no closing quote
        if text[i + 1:i + 2] == "\\":
            end = text.find("'", i + 2)
            return i if end < 0 or end - i > 12 else end + 1
        if text[i + 2:i + 3] == "'":
            return i + 3
        return i
    return i


def matching(text: str, open_idx: int) -> Optional[int]:
    """Index of the delimiter closing the group opened at `open_idx`."""
    if open_idx < 0 or open_idx >= len(text) or text[open_idx] not in _OPEN:
        return None
    stack = [_OPEN[text[open_idx]]]
    i = open_idx + 1
    n = len(text)
    while i < n:
        j = _skip_literal(text, i)
        if j != i:
            i = j
            continue
        ch = text[i]
        if ch in _OPEN:
            stack.append(_OPEN[ch])
        elif ch in _CLOSE:
            if not stack or ch != stack[-1]:
                return None
            stack.pop()
            if not stack:
                return i
        i += 1
    return None


def split_top(body: str, *, angle: bool = False) -> List[Tuple[str, int]]:
    """Top-level comma-separated parts of a group body -> [(text, offset of
    the stripped text in body)]. `angle`: `<..>` also nests (generic args)."""
    out: List[Tuple[str, int]] = []
    depth = 0
    start = 0
    i = 0
    n = len(body)
    while i < n:
        j = _skip_literal(body, i)
        if j != i:
            i = j
            continue
        ch = body[i]
        if ch in _OPEN or (angle and ch == "<"):
            depth += 1
        elif ch in _CLOSE or (angle and ch == ">" and body[i - 1:i] != "-" and depth > 0):
            depth -= 1
        elif ch == "," and depth == 0:
            part = body[start:i]
            lead = len(part) - len(part.lstrip())
            if part.strip():
                out.append((part.strip(), start + lead))
            start = i + 1
        i += 1
    part = body[start:]
    lead = len(part) - len(part.lstrip())
    if part.strip():
        out.append((part.strip(), start + lead))
    return out


def line_offsets(text: str) -> List[int]:
    offs = [0]
    for m in re.finditer("\n", text):
        offs.append(m.end())
    return offs


def offset_of(offs: List[int], line: int, col: int) -> Optional[int]:
    if line < 1 or line > len(offs):
        return None
    return offs[line - 1] + max(int(col), 0)


def line_of(offs: List[int], offset: int) -> int:
    lo, hi = 0, len(offs) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if offs[mid] <= offset:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


def call_args_at(text: str, offs: List[int], line: int, col: int, name: str) -> Optional[List[Tuple[str, int]]]:
    """Argument texts (absolute offsets) of the call whose callee name token
    `name` starts at (line, col) -- the rustparser `pos` of a call / method
    call; None when the text there is not `name` followed by `(`."""
    at = offset_of(offs, line, col)
    if at is None or text[at:at + len(name)] != name:
        return None
    i = at + len(name)
    m = re.compile(r"\s*(?:::\s*<[^()]*?>\s*)?\(").match(text, i)
    if not m:
        return None
    open_idx = m.end() - 1
    close = matching(text, open_idx)
    if close is None:
        return None
    return [(t, open_idx + 1 + o) for t, o in split_top(text[open_idx + 1:close], angle=False)]


def macro_body(text: str, start: int) -> Optional[Tuple[int, int]]:
    """(open, close) of the delimiter group of a macro invocation whose `!`
    is at or after `start` (`routes![..]`, `view! {..}`, `html!(..)`)."""
    m = re.compile(r"\s*!\s*([\[({])").match(text, start)
    if not m:
        return None
    open_idx = m.end() - 1
    close = matching(text, open_idx)
    return (open_idx, close) if close is not None else None


def item_body(text: str, pattern: str, start: int = 0) -> Optional[Tuple[int, int, int]]:
    """(match start, body open, body close) of the first item matching the
    regex `pattern` (which must end before the item's `{`)."""
    m = re.compile(pattern).search(text, start)
    if not m:
        return None
    i = m.end()
    depth = 0
    while i < len(text):
        j = _skip_literal(text, i)
        if j != i:
            i = j
            continue
        ch = text[i]
        if ch == ";" and depth == 0:
            return None
        if ch in "(<[":
            depth += 1
        elif ch in ")>]" and depth > 0:
            if not (ch == ">" and text[i - 1:i] == "-"):
                depth -= 1
        elif ch == "{" and depth == 0:
            close = matching(text, i)
            return (m.start(), i, close) if close is not None else None
        i += 1
    return None


_PATH = re.compile(r"^(?:::)?[A-Za-z_][A-Za-z0-9_]*(?:\s*::\s*(?:<[^<>]*>|[A-Za-z_][A-Za-z0-9_]*))*$")


def plain_path(text: str) -> Optional[str]:
    """`a::b::c` / `f::<T>` -> path without spaces / turbofish; None for any
    other expression."""
    t = text.strip()
    if not _PATH.match(t):
        return None
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"::<[^<>]*>", "", t)
    return t.lstrip(":") or None
