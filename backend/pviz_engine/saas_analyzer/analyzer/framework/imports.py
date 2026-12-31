# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/imports.py
"""
Import-evidence extraction for framework detection (FW-02, pass F01).

Per language, the import / use / require specifiers a source file declares,
read from comment-stripped source (Python: stdlib `ast`). These are module /
package identities as written (`github.com/gin-gonic/gin`,
`org.springframework.web.bind.annotation.GetMapping`, `@nestjs/common`,
`actix_web`), matched against the catalog on a path/segment boundary only.
Rust additionally reports the crate of an attribute path (`#[tokio::main]`),
which names the crate exactly like a `use` does.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
import re
from typing import List

_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"(?m)(^|[^:\"'])//[^\n]*")


def _strip_c_like(text: str) -> str:
    text = _BLOCK_COMMENT.sub(" ", text)
    return _LINE_COMMENT.sub(lambda m: m.group(1), text)


_GO_IMPORT_SINGLE = re.compile(r'(?m)^\s*import\s+(?:[\w.]+\s+)?"([^"]+)"')
_GO_IMPORT_BLOCK = re.compile(r"(?ms)^\s*import\s*\((.*?)\)")
_GO_BLOCK_SPEC = re.compile(r'(?m)^\s*(?:[\w.]+\s+)?"([^"]+)"')


def go_imports(text: str) -> List[str]:
    t = _BLOCK_COMMENT.sub(" ", text)
    t = re.sub(r"(?m)//[^\n]*", "", t)
    out = [m.group(1) for m in _GO_IMPORT_SINGLE.finditer(t)]
    for block in _GO_IMPORT_BLOCK.finditer(t):
        out.extend(m.group(1) for m in _GO_BLOCK_SPEC.finditer(block.group(1)))
    return sorted(set(out))


_JVM_IMPORT = re.compile(r"(?m)^\s*import\s+(?:static\s+)?([A-Za-z_][\w.]*)(?:\.\*)?\s*(?:as\s+\w+)?\s*;?\s*$")


def jvm_imports(text: str) -> List[str]:
    return sorted({m.group(1) for m in _JVM_IMPORT.finditer(_strip_c_like(text))})


_TS_FROM = re.compile(r"""\b(?:import|export)\b[^;'"`]*?\bfrom\s*["']([^"']+)["']""", re.S)
_TS_BARE = re.compile(r"""(?m)^\s*import\s*["']([^"']+)["']""")
_TS_CALL = re.compile(r"""\b(?:require|import)\s*\(\s*["']([^"']+)["']\s*\)""")


def ts_imports(text: str) -> List[str]:
    t = _strip_c_like(text)
    out = set()
    for rx in (_TS_FROM, _TS_BARE, _TS_CALL):
        out.update(m.group(1) for m in rx.finditer(t))
    return sorted(s for s in out if s and not s.startswith("."))


_RS_USE = re.compile(r"(?m)^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+(?:::)?([A-Za-z_]\w*)")
_RS_EXTERN = re.compile(r"(?m)^\s*extern\s+crate\s+([A-Za-z_]\w*)")
_RS_ATTR = re.compile(r"#!?\[\s*([A-Za-z_]\w*)::")
_RS_LOCAL = frozenset({"crate", "self", "super", "std", "core", "alloc"})


def rust_imports(text: str) -> List[str]:
    t = _strip_c_like(text)
    out = set()
    for rx in (_RS_USE, _RS_EXTERN, _RS_ATTR):
        out.update(m.group(1) for m in rx.finditer(t))
    return sorted(s for s in out if s not in _RS_LOCAL)


_RB_REQUIRE = re.compile(r"""(?m)^\s*require\s*\(?\s*["']([^"']+)["']""")


def ruby_imports(text: str) -> List[str]:
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    return sorted({m.group(1) for m in _RB_REQUIRE.finditer("\n".join(lines))})


def python_imports(text: str) -> List[str]:
    try:
        tree = ast.parse(text)
    except Exception as _exc:
        swallowed("analyzer/framework/imports:python_imports", _exc)
        return []
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names if a.name)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            out.add(node.module)
    return sorted(out)


EXTRACTORS = {
    "go": go_imports,
    "java": jvm_imports,
    "kotlin": jvm_imports,
    "typescript_javascript": ts_imports,
    "rust": rust_imports,
    "ruby": ruby_imports,
    "python": python_imports,
}


def file_imports(language: str, text: str) -> List[str]:
    fn = EXTRACTORS.get(language)
    return fn(text) if fn is not None else []
