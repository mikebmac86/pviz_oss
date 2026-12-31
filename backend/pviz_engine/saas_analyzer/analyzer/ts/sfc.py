# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/sfc.py
"""
Single-file-component ingestion (FW-20, campaign PVIZ-FRAMEWORK-20261020,
pass F04): `.vue`, `.svelte`, `.astro` files enter the TS/JS pipeline ONLY
when the framework is detected for the file's npm manifest scope (a
manifest -- own package.json or an ancestor workspace root -- declares
vue / nuxt, svelte / @sveltejs/kit, or astro). A file in an undetected
scope is never parsed (control: same files, no dependency -> no node
change).

Script blocks are located with the offline tree-sitter grammars
(tree-sitter-language-pack `vue` / `svelte` / `astro`):

  vue     every top-level <script> / <script setup> block
  svelte  <script context="module"> / <script module> and the instance
          <script>
  astro   the `---` frontmatter (TypeScript); client <script> tags are
          browser modules of their own and are NOT ingested

The script text is parsed with the TS / TSX / JS grammar as a MASKED copy of
the whole file: every byte outside a script block is a space (line breaks
kept), so byte offsets, lines and columns of every script fact are the SFC's
own (line mapping is the identity). The node id is the SFC path; its `lang`
is the script language (ts / js), its `sfc` facts name the kind.

Template element facts (tag, line, col, member chain, dynamic marker) are
read from the same SFC grammar tree, outside script / style blocks, for the
component model (FW-21). A missing grammar is a degradation: the file is
not ingested and the run reports it (no regex fallback).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SFC_SUFFIXES: Dict[str, str] = {".vue": "vue", ".svelte": "svelte", ".astro": "astro"}
# npm packages whose manifest declaration enables a SFC kind in a scope
SFC_PACKAGES: Dict[str, Tuple[str, ...]] = {
    "vue": ("vue", "nuxt"),
    "svelte": ("svelte", "@sveltejs/kit"),
    "astro": ("astro",),
}
SFC_FRAMEWORK: Dict[str, Tuple[str, ...]] = {"vue": ("vue", "nuxt"), "svelte": ("svelte",), "astro": ("astro",)}

# directories never searched when no discovery candidate list is given
_SKIP_DIRS = frozenset({
    ".git", "node_modules", "dist", "build", "out", "coverage", ".next", ".nuxt", ".output", ".svelte-kit",
    ".astro", ".turbo", ".cache", ".vercel", ".netlify", "vendor", "third_party", ".pviz_store",
})
_MEMBER_AFTER_TAG = re.compile(rb"(?:\.[A-Za-z_$][\w$]*)+")


def sfc_kind(rel: str) -> Optional[str]:
    return SFC_SUFFIXES.get(PurePosixPath(rel).suffix.lower())


@lru_cache(maxsize=None)
def _grammar(kind: str) -> Any:
    try:
        from tree_sitter_language_pack import get_parser  # type: ignore

        return get_parser(kind)
    except Exception:
        return None


def grammar_available(kind: str) -> bool:
    return _grammar(kind) is not None


@dataclass
class SfcFacts:
    kind: str
    masked: bytes
    grammar: str                      # typescript | tsx | javascript
    script_lang: str                  # ts | js
    scripts: List[Dict[str, Any]] = field(default_factory=list)
    elements: List[Dict[str, Any]] = field(default_factory=list)

    def to_meta(self) -> Dict[str, Any]:
        return {"kind": self.kind, "script_lang": self.script_lang, "scripts": list(self.scripts)}


def _children(node: Any) -> List[Any]:
    return [node.child(i) for i in range(node.child_count())]


def _text(data: bytes, node: Any) -> str:
    return data[node.start_byte():node.end_byte()].decode("utf-8", errors="replace")


def _start_tag(element: Any) -> Optional[Any]:
    for ch in _children(element):
        if ch.kind() in ("start_tag", "self_closing_tag"):
            return ch
    return None


def _attrs(data: bytes, tag: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for ch in _children(tag):
        k = ch.kind()
        if k == "attribute":
            name = next((c for c in _children(ch) if c.kind() == "attribute_name"), None)
            if name is None:
                continue
            val = ""
            for c in _children(ch):
                if c.kind() in ("quoted_attribute_value", "attribute_value"):
                    val = _text(data, c).strip("'\"")
                elif c.kind() in ("expr_attribute_value", "attribute_interpolation"):
                    val = "{" + _text(data, c).strip("{}") + "}"
            out[_text(data, name)] = val
        elif k == "directive_attribute":
            out[_text(data, ch).split("=", 1)[0]] = "{directive}"
    return out


def _tag_name(data: bytes, tag: Any) -> Optional[Any]:
    return next((c for c in _children(tag) if c.kind() == "tag_name"), None)


def _script_lang(attrs: Dict[str, str]) -> str:
    lang = (attrs.get("lang") or attrs.get("type") or "").lower()
    if lang in ("ts", "typescript", "text/typescript"):
        return "ts"
    if lang in ("tsx",):
        return "tsx"
    if lang in ("jsx",):
        return "jsx"
    return "js"


def _script_role(kind: str, attrs: Dict[str, str]) -> str:
    if kind == "vue":
        return "setup" if "setup" in attrs else "script"
    if kind == "svelte":
        return "module" if attrs.get("context") == "module" or "module" in attrs else "instance"
    return "script"


def parse_sfc(kind: str, data: bytes) -> Optional[SfcFacts]:
    """Masked script source + template elements, or None when the grammar is
    unavailable (degradation)."""
    parser = _grammar(kind)
    if parser is None:
        return None
    tree = parser.parse(data.decode("utf-8", errors="replace"))
    root = tree.root_node()
    masked = bytearray(b if b in (10, 13) else 32 for b in data)
    scripts: List[Dict[str, Any]] = []
    langs: List[str] = []
    elements: List[Dict[str, Any]] = []

    def copy(lo: int, hi: int) -> None:
        masked[lo:hi] = data[lo:hi]

    def add_element(el: Any) -> None:
        tag = _start_tag(el)
        nm = _tag_name(data, tag) if tag is not None else None
        if nm is None:
            return
        name = _text(data, nm)
        p = nm.start_position()
        rec: Dict[str, Any] = {"tag": name, "pos": int(nm.start_byte()), "line": int(p.row) + 1,
                               "col": int(p.column)}
        if kind == "vue":
            m = _MEMBER_AFTER_TAG.match(data, nm.end_byte())
            if m is not None:
                rec["member"] = m.group(0)[1:].decode("utf-8", errors="replace")
        attrs = _attrs(data, tag)
        if kind == "vue" and name == "component" and any(a in attrs for a in (":is", "v-bind:is")):
            rec["dynamic"] = True
        elif kind == "vue" and name == "component" and attrs.get("is"):
            rec["static_is"] = attrs["is"]
        if kind == "svelte" and name == "svelte:component":
            rec["dynamic"] = True
        elements.append(rec)

    def walk_template(node: Any) -> None:
        k = node.kind()
        if k in ("script_element", "style_element", "frontmatter"):
            return
        if k == "element":
            add_element(node)
        for ch in _children(node):
            walk_template(ch)

    for top in _children(root):
        k = top.kind()
        if k == "script_element":
            tag = _start_tag(top)
            attrs = _attrs(data, tag) if tag is not None else {}
            raw = next((c for c in _children(top) if c.kind() == "raw_text"), None)
            if kind == "astro":
                continue  # client-side module, not the component's script
            if raw is None:
                continue
            copy(raw.start_byte(), raw.end_byte())
            lang = _script_lang(attrs)
            langs.append(lang)
            scripts.append({"role": _script_role(kind, attrs), "lang": lang,
                            "start_line": int(raw.start_position().row) + 1,
                            "end_line": int(raw.end_position().row) + 1})
        elif k == "frontmatter" and kind == "astro":
            block = next((c for c in _children(top) if c.kind() == "frontmatter_js_block"), None)
            if block is not None:
                copy(block.start_byte(), block.end_byte())
                langs.append("ts")
                scripts.append({"role": "frontmatter", "lang": "ts",
                                "start_line": int(block.start_position().row) + 1,
                                "end_line": int(block.end_position().row) + 1})
        elif k == "template_element" and kind == "vue":
            for ch in _children(top):
                walk_template(ch)
        elif kind in ("svelte", "astro"):
            walk_template(top)
    if "tsx" in langs:
        grammar, script_lang = "tsx", "ts"
    elif "ts" in langs or kind == "astro":
        grammar, script_lang = "typescript", "ts"
    else:
        grammar, script_lang = "javascript", "js"
    return SfcFacts(kind=kind, masked=bytes(masked), grammar=grammar, script_lang=script_lang,
                    scripts=scripts, elements=elements)


def _enabled_scopes(repo_root: Path) -> Tuple[Any, Dict[str, set]]:
    """(manifest index, sfc kind -> npm scopes whose visible deps declare it)."""
    from analyzer.framework.manifests import build_manifest_index

    idx = build_manifest_index(repo_root)
    out: Dict[str, set] = {k: set() for k in SFC_PACKAGES}
    for scope in idx.scopes("npm"):
        names = {d.coordinate for d in idx.visible_deps("npm", scope)}
        for k, pkgs in SFC_PACKAGES.items():
            if names & set(pkgs):
                out[k].add(scope)
    return idx, out


def _walk_candidates(repo_root: Path) -> List[str]:
    out: List[str] = []
    for dirpath, dirnames, filenames in os.walk(repo_root):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        for fn in filenames:
            if Path(fn).suffix.lower() in SFC_SUFFIXES:
                out.append((Path(dirpath) / fn).relative_to(repo_root).as_posix())
    return sorted(out)


def select_sfc_files(repo_root: Path, candidates: Optional[Sequence[Path]] = None) -> Tuple[List[str], Dict[str, Any]]:
    """Repo-relative SFC files to ingest + a selection report.

    `candidates`: the discovery manifest's SFC rows (product path); None
    walks `repo_root` (direct analyzer calls). A candidate is ingested only
    when its kind is enabled in its npm manifest scope; vendored copies
    never are."""
    from analyzer.framework.manifests import is_vendored

    root = Path(repo_root).resolve()
    if candidates is None:
        rels = _walk_candidates(root)
    else:
        rels = []
        for p in candidates:
            try:
                rels.append(Path(p).resolve().relative_to(root).as_posix())
            except Exception:
                continue
        rels = sorted({r for r in rels if sfc_kind(r)})
    report: Dict[str, Any] = {"candidates": len(rels), "selected": 0, "not_detected": 0, "vendored": 0,
                              "degraded": 0, "by_kind": {}}
    if not rels:
        return [], report
    idx, enabled = _enabled_scopes(root)
    out: List[str] = []
    for rel in rels:
        if is_vendored(rel):
            report["vendored"] += 1
            continue
        kind = sfc_kind(rel)
        scope = idx.scope_for("npm", rel)
        if kind is None or scope is None or scope not in enabled.get(kind, ()):
            report["not_detected"] += 1
            continue
        if not grammar_available(kind):
            # degradation: reported (TS run meta + framework diagnostics), never guessed
            report["degraded"] += 1
            report.setdefault("degraded_files", []).append(rel)
            continue
        out.append(rel)
        report["by_kind"][kind] = report["by_kind"].get(kind, 0) + 1
    report["selected"] = len(out)
    return out, report
