# SPDX-License-Identifier: AGPL-3.0-only
"""PVIZ-131 (PASS-60): comment blanking for the dead-code source-occurrence
fallback.

`dead_code._generic_source_counts` decides "the declaration identifier
occurs exactly once in source" by counting identifier occurrences in the raw
file text, so a private helper mentioned only in its own doc comment (or in
any comment) counted as used. This module blanks comments out of that text
before counting. It is not a lexer: the comment spans come from parsers the
analyzer already ships --

  - Python: the standard-library `tokenize` (COMMENT tokens);
  - Go, Java, Kotlin, Rust, Ruby, TypeScript/TSX, JavaScript: the
    tree-sitter grammars of `tree_sitter_language_pack` (already the TS/JS
    pipeline's parser runtime), outermost `comment` / `line_comment` /
    `block_comment` / `multiline_comment` nodes.

Blanking replaces every comment character except line breaks with a space,
so line numbers (class-span fallback, detail lines) are unchanged.

Conservative by construction: the only error that could create a dead-code
false positive is blanking real code, so any doubt keeps the text as is --
unsupported language, missing grammar, a tokenize error, or a tree-sitter
tree with ERROR/MISSING nodes all return the input unchanged. Comments that
carry identifier references for tooling are kept: Python `# type:` comments,
Go `//go:` and `//export` directives, JSDoc `/** */` blocks in JavaScript
(type annotations naming imports) and `@jsx` pragmas.
"""
from __future__ import annotations

import io
import tokenize
from functools import lru_cache
from pathlib import Path
from typing import Any, List, Optional, Tuple

try:
    from .language_registry import classify_extension_canonical
except ImportError:
    from analyzer.language_registry import classify_extension_canonical

_TS_COMMENT_KINDS = frozenset({"comment", "line_comment", "block_comment", "multiline_comment"})
_TS_GRAMMAR_BY_LANGUAGE = {
    "go": "go",
    "java": "java",
    "kotlin": "kotlin",
    "rust": "rust",
    "ruby": "ruby",
    "typescript": "typescript",
    "javascript": "javascript",
}
_COMMENT_MARKERS = {
    "python": ("#",),
    "ruby": ("#", "=begin"),
}
_C_COMMENT_MARKERS = ("//", "/*")


def _grammar_for(path: str | Path) -> Optional[str]:
    suffix = Path(str(path)).suffix.lower()
    language = classify_extension_canonical(suffix)
    if language == "python":
        return "python"
    if language == "typescript" and suffix == ".tsx":
        return "tsx"
    return _TS_GRAMMAR_BY_LANGUAGE.get(language or "")


def strip_comments_for_occurrences(path: str | Path, text: str) -> str:
    """`text` with its comments blanked (line breaks kept) when `path`'s
    language has a bounded comment route; otherwise `text` unchanged."""
    grammar = _grammar_for(path)
    if grammar is None or not text:
        return text
    markers = _COMMENT_MARKERS.get(grammar, _C_COMMENT_MARKERS)
    if not any(m in text for m in markers):
        return text
    try:
        return _strip_cached(grammar, text)
    except Exception:
        return text


@lru_cache(maxsize=64)
def _strip_cached(grammar: str, text: str) -> str:
    # The import-symbol fallback re-reads the same file once per imported
    # name; the cache keeps that to one parse per text.
    if grammar == "python":
        return _strip_python(text)
    return _strip_tree_sitter(grammar, text)


def _strip_python(text: str) -> str:
    lines = io.StringIO(text).readlines()
    spans: List[Tuple[int, int, int]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type != tokenize.COMMENT:
                continue
            if tok.string[1:].lstrip().startswith("type:"):
                continue
            (srow, scol), (erow, ecol) = tok.start, tok.end
            if srow != erow:
                return text
            spans.append((srow - 1, scol, ecol))
    except (tokenize.TokenError, SyntaxError, IndentationError):
        return text
    for row, start, end in spans:
        line = lines[row]
        lines[row] = line[:start] + " " * (end - start) + line[end:]
    return "".join(lines)


@lru_cache(maxsize=None)
def _parser(grammar: str) -> Any:
    from tree_sitter_language_pack import get_parser  # type: ignore

    return get_parser(grammar)


def _keep_comment(grammar: str, comment: bytes) -> bool:
    if grammar == "go":
        return comment.startswith(b"//go:") or comment.startswith(b"//export ")
    if grammar in ("javascript", "typescript", "tsx"):
        if b"@jsx" in comment:
            return True
        return grammar == "javascript" and comment.startswith(b"/**")
    return False


def _strip_tree_sitter(grammar: str, text: str) -> str:
    tree = _parser(grammar).parse(text)
    root = tree.root_node()
    if root.has_error():
        return text
    data = bytearray(text.encode("utf-8"))
    spans: List[Tuple[int, int]] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.kind() in _TS_COMMENT_KINDS:
            spans.append((node.start_byte(), node.end_byte()))
            continue
        stack.extend(node.child(i) for i in range(node.child_count()))
    for start, end in spans:
        if _keep_comment(grammar, bytes(data[start:end])):
            continue
        for i in range(start, end):
            if data[i] not in (0x0A, 0x0D):
                data[i] = 0x20
    return data.decode("utf-8", errors="replace")
