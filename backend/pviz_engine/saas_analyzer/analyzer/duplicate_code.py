# SPDX-License-Identifier: AGPL-3.0-only
# backend/saas_analyzer/analyzer/duplicate_code.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import os
import re
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Mapping, Optional, Tuple, Iterable, Set
from datetime import datetime, timezone
from pathlib import Path

try:
    from .language_registry import EXTENSION_TO_COMMENT_STYLE
except ImportError:  # pragma: no cover - imported as a top-level module
    from analyzer.language_registry import EXTENSION_TO_COMMENT_STYLE

CloneScope = Literal["block", "function", "class", "file"]
CloneMatch = Literal["exact_normalized", "exact_raw", "near_miss", "structural"]

@dataclass
class CloneMember:
    file_id: str
    start_line: int
    end_line: int

@dataclass
class CloneGroup:
    id: str
    kind: CloneScope
    match: CloneMatch
    token_len: int
    score: float
    members: List[CloneMember] = field(default_factory=list)
    norm: str = ""
    window_lines: int = 0
    signature: str = ""
    preview: str = ""
    category: str = ""
    files: int = 0
    severity: int = 0

@dataclass
class DuplicateCodeReport:
    version: str
    generated_at: str
    groups: List[CloneGroup] = field(default_factory=list)
    files_with_clones: int = 0
    summary: Dict[str, Any] = field(default_factory=dict)

@dataclass(frozen=True)
class _Occurrence:
    file_id: str
    pos: int
    start_line: int
    end_line: int

@dataclass
class _RawStats:
    total_windows: int = 0
    multi_hit_windows: int = 0
    cross_file_windows: int = 0
    kept_windows: int = 0


def _p(*parts) -> None:
    try:
        print("[DUP]", *parts)
    except Exception:
        pass


def _cfgval(cfg: Any, name: str, default: Any) -> Any:
    try:
        if isinstance(cfg, Mapping):
            return cfg.get(name, default)
        return getattr(cfg, name, default)
    except Exception as _exc:
        swallowed("analyzer/duplicate_code:_cfgval", _exc)
        return default


def _abs_path(path: str, scan_root: Optional[str | Path]) -> str:
    if not path:
        return path
    p = Path(path)
    if p.is_absolute():
        return p.as_posix()
    if scan_root:
        return (Path(scan_root) / p).as_posix()
    return p.as_posix()


_COMMENT_RE = re.compile(r"#.*$")
_IDENT_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\b")
_WORD_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")

_KEYWORDS = {
    # Python
    "def", "class", "return", "if", "elif", "else", "for", "while", "try", "except", "finally",
    "with", "as", "from", "import", "pass", "break", "continue", "yield", "lambda", "in", "is",
    "and", "or", "not", "True", "False", "None", "async", "await", "raise", "global", "nonlocal",
    # JS / TS
    "function", "const", "let", "var", "export", "default", "extends", "implements", "interface",
    "type", "enum", "namespace", "new", "this", "super", "throw", "catch", "switch", "case", "typeof",
    "instanceof", "delete", "void", "undefined", "null", "true", "false", "public", "private", "protected",
    "readonly", "static", "get", "set", "of",
    # Java / Kotlin / C#-like
    "package", "record", "abstract", "final", "synchronized", "throws", "throw", "native", "volatile",
    "transient", "sealed", "permits", "data", "object", "fun", "val", "when", "companion", "override",
    "open", "internal", "suspend", "by", "where", "init", "constructor",
    # Go
    "func", "struct", "map", "chan", "go", "defer", "select", "range", "package", "fallthrough",
    # Rust
    "fn", "struct", "trait", "impl", "mod", "pub", "crate", "self", "Self", "use", "match", "mut",
    "ref", "move", "unsafe", "dyn", "where", "loop", "extern",
    # Ruby
    "module", "end", "do", "unless", "until", "begin", "rescue", "ensure", "require", "include", "extend",
    "attr_reader", "attr_writer", "attr_accessor", "nil", "true", "false",
}

# PVIZ-054 (PASS-47): comment syntax for every registered language extension
# comes from analyzer/language_registry.py (LanguageSpec.comment_style), so a
# new registry extension can never silently lose comment stripping. Only
# non-engine file types (no dedicated pipeline, not in the registry) are
# listed here.
_EXTRA_C_FAMILY_EXTS = frozenset({
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".cs", ".swift",
})
_EXTRA_HASH_COMMENT_EXTS = frozenset({".sh", ".bash", ".zsh", ".ps1"})
_SQL_COMMENT_EXTS = frozenset({".sql"})


def _registry_exts_with_style(style: str) -> frozenset:
    return frozenset(ext for ext, st in EXTENSION_TO_COMMENT_STYLE.items() if st == style)


_C_FAMILY_EXTS = _registry_exts_with_style("c_family") | _EXTRA_C_FAMILY_EXTS
_HASH_COMMENT_EXTS = _registry_exts_with_style("hash") | _EXTRA_HASH_COMMENT_EXTS


def _strip_comments_for_language(raw: str, *, ext: str, in_block: bool) -> Tuple[str, bool]:
    out: List[str] = []
    i = 0
    quote: Optional[str] = None
    escaped = False
    ext = ext.lower()

    while i < len(raw):
        if in_block:
            j = raw.find("*/", i)
            if j < 0:
                return "".join(out), True
            i = j + 2
            in_block = False
            continue

        ch = raw[i]
        nxt = raw[i:i+2]

        if quote is not None:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue

        if ch in {"'", '"', "`"}:
            quote = ch
            out.append(ch)
            i += 1
            continue

        if ext in _C_FAMILY_EXTS and nxt == "/*":
            in_block = True
            i += 2
            continue
        if ext in _C_FAMILY_EXTS and nxt == "//":
            break
        if ext in _HASH_COMMENT_EXTS and ch == "#":
            break
        if ext in _SQL_COMMENT_EXTS and nxt == "--":
            break

        out.append(ch)
        i += 1

    return "".join(out), in_block


def _normalize_line(s: str, *, strip_comments: bool = True, normalize_idents: bool = False) -> str:
    if strip_comments:
        s = _COMMENT_RE.sub("", s)
    s = " ".join(s.rstrip().split())
    if not s:
        return ""
    if normalize_idents:
        def repl(m: re.Match[str]) -> str:
            tok = m.group(1)
            if tok in _KEYWORDS or tok.isdigit():
                return tok
            return "ID"
        s = _IDENT_RE.sub(repl, s)
    return s


def _preprocess_file(apath: str, *, normalize_idents: bool) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    ext = Path(apath).suffix.lower()
    in_block = False
    try:
        with open(apath, "r", encoding="utf-8", errors="ignore") as f:
            for i, raw in enumerate(f, start=1):
                stripped, in_block = _strip_comments_for_language(raw, ext=ext, in_block=in_block)
                nl = _normalize_line(stripped, strip_comments=False, normalize_idents=normalize_idents)
                if nl:
                    out.append((i, nl))
    except Exception as _exc:
        swallowed("analyzer/duplicate_code:_preprocess_file", _exc)
        pass
    return out


def _build_raw_windows(
    files: List[Tuple[str, str, List[Tuple[int, str]]]],
    *,
    min_lines: int,
    allow_within_file: bool,
) -> Tuple[List[Tuple[Tuple[str, ...], List[_Occurrence]]], _RawStats]:
    stats = _RawStats()
    index: Dict[Tuple[str, ...], List[_Occurrence]] = {}

    for file_id, _ap, norm_lines in files:
        if len(norm_lines) < min_lines:
            continue
        text = [t for _, t in norm_lines]
        for pos in range(0, len(text) - min_lines + 1):
            win = tuple(text[pos:pos + min_lines])
            stats.total_windows += 1
            occ = _Occurrence(
                file_id=file_id,
                pos=pos,
                start_line=norm_lines[pos][0],
                end_line=norm_lines[pos + min_lines - 1][0],
            )
            index.setdefault(win, []).append(occ)

    out: List[Tuple[Tuple[str, ...], List[_Occurrence]]] = []
    for key_lines, occs in index.items():
        if len(occs) < 2:
            continue
        stats.multi_hit_windows += 1
        file_ids = {o.file_id for o in occs}
        if len(file_ids) >= 2:
            stats.cross_file_windows += 1
        if allow_within_file or len(file_ids) >= 2:
            out.append((key_lines, occs))

    stats.kept_windows = len(out)
    return out, stats


def _classify_snippet(lines: Tuple[str, ...]) -> str:
    if not lines:
        return "block"
    non_empty = [ln.strip() for ln in lines if ln.strip()]
    if not non_empty:
        return "block"

    first = non_empty[0]
    header_prefixes = (
        "import ", "from ", "use ", "require ", "package ", "using ",
        "'use ", '"use ',
    )
    if first.startswith(header_prefixes):
        # Short clone spans that begin in an import/header are poor
        # refactoring signals even when the sliding/maximal span reaches the
        # next declaration.  Keep longer mixed regions so genuinely repeated
        # implementation bodies are not hidden merely because an import is
        # adjacent to them.
        if len(non_empty) <= 8:
            return "header"

        body_markers = (
            "def ", "class ", "function ", "func ", "fn ", "struct ",
            "module ", "fun ", "export function ", "export class ",
            "const ", "let ", "var ", "return ", "if ", "for ", "while ",
        )
        body_lines = sum(1 for ln in non_empty[1:] if ln.startswith(body_markers))
        if body_lines < 3:
            return "header"

    # Normalized multiline imports often lose the opening `import {` in a
    # shifted window. Low-information continuation fragments and punctuation-
    # dominated spans are not useful clone findings on their own.
    simple = 0
    punctuation_only = 0
    for ln in non_empty:
        s = ln.strip()
        if re.fullmatch(r"[{}\[\]();,]+", s):
            simple += 1
            punctuation_only += 1
        elif re.fullmatch(r"ID\s*,?", s):
            simple += 1
        elif re.fullmatch(r"ID(?:\.ID)*\s*\((?:ID\s*,?\s*)*\)\s*;?", s):
            simple += 1

    simple_ratio = simple / max(1, len(non_empty))
    if simple_ratio >= 0.70:
        return "boilerplate"

    if (
        len(non_empty) <= 6
        and re.fullmatch(r"[{}\[\]();,]+", first)
        and (punctuation_only >= 2 or simple >= 3)
    ):
        return "boilerplate"

    body_prefixes = (
        "def ", "class ", "function ", "func ", "fn ", "struct ",
        "module ", "fun ", "export function ", "export class ",
    )
    if first.startswith(body_prefixes):
        return "body"
    return "block"


def _severity_for_group(num_lines: int, file_ids: Set[str]) -> int:
    return int(max(0, num_lines) * max(0, len(file_ids) - 1))


def _maximal_candidates(
    raw: List[Tuple[Tuple[str, ...], List[_Occurrence]]],
    prepped_by_id: Dict[str, List[Tuple[int, str]]],
    *,
    min_lines: int,
) -> Tuple[List[Tuple[Tuple[str, ...], List[_Occurrence]]], int]:
    """Merge overlapping exact windows into maximal aligned clone regions.

    The safe merge path is intentionally conservative: it is used only when a
    raw window occurs exactly once in each participating file.  Windows from the
    same aligned regions have the same file set and normalized-position offsets.
    Repeated-window cases are retained as individual candidates rather than being
    merged speculatively.
    """
    simple_buckets: Dict[Tuple[Tuple[str, ...], Tuple[int, ...]], List[Tuple[int, Tuple[str, ...], List[_Occurrence]]]] = {}
    complex_items: List[Tuple[Tuple[str, ...], List[_Occurrence]]] = []

    for key_lines, occs in raw:
        by_file: Dict[str, List[_Occurrence]] = {}
        for o in occs:
            by_file.setdefault(o.file_id, []).append(o)

        files = tuple(sorted(by_file))
        if len(files) >= 2 and all(len(by_file[f]) == 1 for f in files):
            anchor = files[0]
            anchor_pos = by_file[anchor][0].pos
            offsets = tuple(by_file[f][0].pos - anchor_pos for f in files)
            bucket_key = (files, offsets)
            simple_buckets.setdefault(bucket_key, []).append((anchor_pos, key_lines, occs))
        else:
            complex_items.append((key_lines, occs))

    merged: List[Tuple[Tuple[str, ...], List[_Occurrence]]] = []
    merged_window_count = 0

    for (files, offsets), items in simple_buckets.items():
        items.sort(key=lambda x: x[0])
        cluster: List[Tuple[int, Tuple[str, ...], List[_Occurrence]]] = []
        cluster_end = -1

        def flush() -> None:
            nonlocal merged_window_count
            if not cluster:
                return
            start_pos = cluster[0][0]
            end_pos = max(x[0] for x in cluster) + min_lines - 1
            anchor = files[0]
            anchor_lines = prepped_by_id.get(anchor) or []
            if start_pos < 0 or end_pos >= len(anchor_lines):
                # Defensive fallback: retain the first exact window.
                merged.append((cluster[0][1], cluster[0][2]))
                return

            key_lines = tuple(t for _, t in anchor_lines[start_pos:end_pos + 1])
            occs_out: List[_Occurrence] = []
            for file_id, offset in zip(files, offsets):
                seq = prepped_by_id.get(file_id) or []
                s = start_pos + offset
                e = end_pos + offset
                if s < 0 or e >= len(seq):
                    merged.append((cluster[0][1], cluster[0][2]))
                    return
                occs_out.append(_Occurrence(
                    file_id=file_id,
                    pos=s,
                    start_line=seq[s][0],
                    end_line=seq[e][0],
                ))
            merged.append((key_lines, occs_out))
            merged_window_count += max(0, len(cluster) - 1)

        for item in items:
            pos = item[0]
            item_end = pos + min_lines - 1
            if not cluster:
                cluster = [item]
                cluster_end = item_end
            elif pos <= cluster_end + 1:
                cluster.append(item)
                cluster_end = max(cluster_end, item_end)
            else:
                flush()
                cluster = [item]
                cluster_end = item_end
        flush()

    merged.extend(complex_items)
    return merged, merged_window_count


def _candidate_to_group(
    key_lines: Tuple[str, ...],
    occs: List[_Occurrence],
    *,
    gid: str,
    norm_desc: str,
) -> CloneGroup:
    mem_objs = [
        CloneMember(file_id=o.file_id, start_line=o.start_line, end_line=o.end_line)
        for o in occs
    ]
    file_ids = {o.file_id for o in occs}
    category = _classify_snippet(key_lines)
    try:
        signature = hashlib.sha1("\n".join(key_lines).encode("utf-8", errors="ignore")).hexdigest()
    except Exception:
        signature = ""
    return CloneGroup(
        id=gid,
        kind="block",
        match="exact_normalized",
        token_len=len(key_lines),
        score=1.0,
        members=mem_objs,
        norm=norm_desc,
        window_lines=len(key_lines),
        signature=signature,
        preview=(key_lines[0].strip() if key_lines else ""),
        category=category,
        files=len(file_ids),
        severity=_severity_for_group(len(key_lines), file_ids),
    )


# ----------------------------------------------------------------------------------------------------
# REMEDIATION Phase 5 item 2: near-miss clones.
#
# Two regions in two files are a near-miss clone when they agree line for line (after the same
# normalization as the exact detector) except for a few changed, added or removed lines. Found by
# seed-and-chain:
#   seeds   windows of _NEAR_SEED_LINES normalized lines that occur in two files (a window that occurs
#           more than _NEAR_MAX_SEED_HITS times is boilerplate and seeds nothing);
#   chain   for a pair of files, consecutive seeds are joined while the gap between them is at most
#           _NEAR_MAX_GAP lines on either side and the two gaps differ by at most _NEAR_MAX_SHIFT lines
#           (a changed line leaves both gaps equal, an added or removed line shifts one side);
#   keep    a chain that covers at least `min_lines` matching lines, whose matching share of the larger
#           region is at least _NEAR_MIN_SIMILARITY, that has at least one non-matching line (otherwise
#           it is an exact clone, already reported) and that an exact group does not already cover.
# A near-miss group always has exactly two members. `score` is the similarity.
_NEAR_SEED_LINES = 3
_NEAR_MAX_GAP = 3
_NEAR_MAX_SHIFT = 2
_NEAR_MIN_SIMILARITY = 0.7
_NEAR_MAX_SEED_HITS = 12
_NEAR_MAX_PAIR_SEEDS = 4000


def _near_miss_groups(
    prepped: List[Tuple[str, str, List[Tuple[int, str]]]],
    *,
    exact: List[CloneGroup],
    min_lines: int,
    norm_desc: str,
    include_headers: bool,
    include_boilerplate: bool,
    max_groups: int,
) -> List[CloneGroup]:
    k = _NEAR_SEED_LINES
    texts: Dict[str, List[str]] = {}
    lines_of: Dict[str, List[int]] = {}
    index: Dict[Tuple[str, ...], List[Tuple[str, int]]] = {}
    for file_id, _ap, norm_lines in prepped:
        if len(norm_lines) < max(k, min_lines):
            continue
        text = [t for _, t in norm_lines]
        texts[file_id] = text
        lines_of[file_id] = [n for n, _ in norm_lines]
        for pos in range(0, len(text) - k + 1):
            index.setdefault(tuple(text[pos:pos + k]), []).append((file_id, pos))

    # (file a, file b) with a < b -> seed positions (pos in a, pos in b)
    pairs: Dict[Tuple[str, str], List[Tuple[int, int]]] = {}
    for win, occs in index.items():
        if len(occs) < 2 or len(occs) > _NEAR_MAX_SEED_HITS or _classify_snippet(win) in ("header", "boilerplate"):
            continue
        for i in range(len(occs)):
            for j in range(i + 1, len(occs)):
                (fa, pa), (fb, pb) = occs[i], occs[j]
                if fa == fb:
                    continue
                if fa > fb:
                    fa, pa, fb, pb = fb, pb, fa, pa
                seeds = pairs.setdefault((fa, fb), [])
                if len(seeds) < _NEAR_MAX_PAIR_SEEDS:
                    seeds.append((pa, pb))

    covered: Dict[str, List[Tuple[int, int]]] = {}
    for g in exact:
        for m in g.members:
            covered.setdefault(m.file_id, []).append((m.start_line, m.end_line))

    def _inside_exact(file_id: str, start: int, end: int) -> bool:
        return any(s <= start and end <= e for s, e in covered.get(file_id, ()))

    out: List[CloneGroup] = []
    for (fa, fb) in sorted(pairs):
        seeds = sorted(set(pairs[(fa, fb)]))
        ta, tb = texts[fa], texts[fb]
        used: Set[Tuple[int, int]] = set()
        for seed in seeds:
            if seed in used:
                continue
            chain = [seed]
            used.add(seed)
            ea, eb = seed[0] + k, seed[1] + k          # exclusive ends of the matched part so far
            matched_a: Set[int] = set(range(seed[0], ea))
            progressed = True
            while progressed:
                progressed = False
                best = None
                for cand in seeds:
                    if cand in used or cand[0] < ea - (k - 1) or cand[1] < eb - (k - 1):
                        continue
                    ga, gb = cand[0] - ea, cand[1] - eb
                    if ga > _NEAR_MAX_GAP or gb > _NEAR_MAX_GAP:
                        if cand[0] - ea > _NEAR_MAX_GAP:
                            break            # seeds are sorted by position in a: nothing nearer follows
                        continue
                    if abs(ga - gb) > _NEAR_MAX_SHIFT:
                        continue
                    best = cand
                    break
                if best is not None:
                    used.add(best)
                    chain.append(best)
                    matched_a.update(range(best[0], best[0] + k))
                    ea, eb = max(ea, best[0] + k), max(eb, best[1] + k)
                    progressed = True
            sa, sb = chain[0][0], chain[0][1]
            span_a, span_b = ea - sa, eb - sb
            matched = len(matched_a)
            larger = max(span_a, span_b)
            if matched < min_lines or larger <= matched or matched / larger < _NEAR_MIN_SIMILARITY:
                continue          # too short, or no non-matching line at all (an exact clone)
            la = (lines_of[fa][sa], lines_of[fa][ea - 1])
            lb = (lines_of[fb][sb], lines_of[fb][eb - 1])
            if _inside_exact(fa, *la) and _inside_exact(fb, *lb):
                continue
            key_lines = tuple(ta[sa:ea])
            category = _classify_snippet(key_lines)
            if (category == "header" and not include_headers) or (category == "boilerplate" and not include_boilerplate):
                continue
            try:
                signature = hashlib.sha1(
                    ("near|" + "\n".join(key_lines) + "|" + "\n".join(tb[sb:eb])).encode("utf-8", errors="ignore")
                ).hexdigest()
            except Exception:
                signature = ""
            out.append(CloneGroup(
                id="",
                kind="block",
                match="near_miss",
                token_len=matched,
                score=round(matched / larger, 3),
                members=[CloneMember(file_id=fa, start_line=la[0], end_line=la[1]),
                         CloneMember(file_id=fb, start_line=lb[0], end_line=lb[1])],
                norm=norm_desc,
                window_lines=larger,
                signature=signature,
                preview=(key_lines[0].strip() if key_lines else ""),
                category=category,
                files=2,
                severity=_severity_for_group(matched, {fa, fb}),
            ))
    out.sort(key=lambda g: (-g.token_len, -g.score, g.members[0].file_id, g.members[0].start_line,
                            g.members[1].file_id, g.members[1].start_line))
    return out[:max_groups]


def analyze_duplicate_code(
    *,
    graph: Dict[str, Any],
    seeds: Optional[List[str]] = None,
    extra_roots: Optional[List[str]] = None,
    cfg: Optional[Dict[str, Any] | Any] = None,
    scan_root: Optional[str | Path] = None,
    parsed_universe: Optional[List[str] | set[str]] = None,
) -> DuplicateCodeReport:
    """Language-neutral normalized exact clone detector.

    Strict mode detects exact normalized windows of ``dup_min_lines`` or more,
    then consolidates overlapping aligned windows into maximal clone regions.
    Import/header and low-information boilerplate clones are suppressed by
    default because they are usually poor agent-facing refactoring signals.
    """
    nodes = graph.get("nodes") or {}
    edges = graph.get("edges") or []
    _ = (seeds, extra_roots)

    _p("BEGIN --- Duplicate Code Analysis")
    _p("graph:", f"nodes={len(nodes)}", f"edges={len(edges)}")

    min_tokens = _cfgval(cfg, "dup_min_tokens", 25)  # retained for compatibility/telemetry
    normalize_idents = bool(_cfgval(cfg, "dup_normalize_idents", True))
    allow_within_file = bool(_cfgval(cfg, "dup_allow_within_file", False))
    min_span_tokens = _cfgval(cfg, "dup_min_span_tokens", 25)  # retained for compatibility/telemetry
    max_groups = int(_cfgval(cfg, "dup_max_groups", 200))
    min_lines = max(2, int(_cfgval(cfg, "dup_min_lines", 5)))
    include_headers = bool(_cfgval(cfg, "dup_include_headers", False))
    include_boilerplate = bool(_cfgval(cfg, "dup_include_boilerplate", False))
    merge_windows = bool(_cfgval(cfg, "dup_merge_windows", True))

    _p(
        "params:",
        f"normalize_idents={normalize_idents}",
        f"allow_within_file={allow_within_file}",
        f"max_groups={max_groups}",
        f"min_lines={min_lines}",
        f"include_headers={include_headers}",
        f"include_boilerplate={include_boilerplate}",
        f"merge_windows={merge_windows}",
    )
    _p("scan_root=", scan_root if scan_root else "<none>")

    from analyzer.ignore_policy import is_generated as _is_generated

    generated_skipped = 0
    uni: Optional[Set[str]] = set(parsed_universe) if parsed_universe else None
    prepped: List[Tuple[str, str, List[Tuple[int, str]]]] = []
    prepped_by_id: Dict[str, List[Tuple[int, str]]] = {}
    missing = 0

    for mid, meta in nodes.items():
        if uni and mid not in uni:
            continue
        rel = str((meta or {}).get("path") or "") or str(mid)
        ap = _abs_path(rel, scan_root)
        if ap and os.path.exists(ap) and _is_generated(rel, Path(ap)):
            # REMEDIATION Phase 5 item 3: a generator's output repeats itself by design; it is not
            # duplicate code anyone can refactor.
            generated_skipped += 1
            continue
        if ap and os.path.exists(ap):
            norm = _preprocess_file(ap, normalize_idents=normalize_idents)
            prepped.append((mid, ap, norm))
            prepped_by_id[mid] = norm
        else:
            _p("skip-missing", mid, "path=", rel)
            missing += 1

    raw, stats = _build_raw_windows(
        prepped,
        min_lines=min_lines,
        allow_within_file=allow_within_file,
    )
    _p(
        "strict:",
        "total_windows=", stats.total_windows,
        "multi_hit=", stats.multi_hit_windows,
        "cross_file=", stats.cross_file_windows,
        "kept_windows=", stats.kept_windows,
    )

    # REMEDIATION Phase 5 item 2: there is no fallback any more. When a repository had no clone of
    # `min_lines` lines, the detector lowered the bar to 3 lines AND allowed matches inside one file, and
    # reported what it then found (`} else {` / `return x` / `}`) as the repository's duplicate code. A
    # repository without clones has none.
    active_min_lines = min_lines

    if merge_windows:
        candidates, merged_window_count = _maximal_candidates(
            raw,
            prepped_by_id,
            min_lines=active_min_lines,
        )
    else:
        candidates = raw
        merged_window_count = 0

    norm_desc = "strip_comments,idents" if normalize_idents else "strip_comments"
    unsuppressed: List[CloneGroup] = []
    suppressed_headers = 0
    suppressed_boilerplate = 0

    for i, (key_lines, occs) in enumerate(candidates, start=1):
        g = _candidate_to_group(key_lines, occs, gid=f"TMP{i:04d}", norm_desc=norm_desc)
        if g.category == "header" and not include_headers:
            suppressed_headers += 1
            continue
        if g.category == "boilerplate" and not include_boilerplate:
            suppressed_boilerplate += 1
            continue
        unsuppressed.append(g)

    # Remove exact duplicate candidate records, then rank meaningful clone spans
    # by duplicated span size and cross-file breadth.
    dedup: Dict[Tuple[str, Tuple[Tuple[str, int, int], ...]], CloneGroup] = {}
    for g in unsuppressed:
        member_key = tuple(sorted((m.file_id, m.start_line, m.end_line) for m in g.members))
        dedup[(g.signature, member_key)] = g
    groups = list(dedup.values())
    # the cap applies to the exact clones, as before; near-miss groups have their own and are added after it
    groups.sort(key=lambda g: (-g.severity, -g.window_lines, -g.files, g.preview, g.signature))
    groups = groups[:max_groups]

    # REMEDIATION Phase 5 item 2: near-miss clones (the same block with a few lines changed), which the
    # exact windows above cannot see: one changed line splits a 12-line clone into pieces shorter than
    # `min_lines`, and nothing is reported.
    near_miss_enabled = bool(_cfgval(cfg, "dup_near_miss", True))
    near = (
        _near_miss_groups(
            prepped, exact=groups, min_lines=min_lines, norm_desc=norm_desc,
            include_headers=include_headers, include_boilerplate=include_boilerplate,
            max_groups=int(_cfgval(cfg, "dup_max_near_miss_groups", 100)),
        ) if near_miss_enabled else []
    )
    groups.extend(near)
    groups.sort(key=lambda g: (-g.severity, -g.window_lines, -g.files, g.match, g.preview, g.signature))

    file_hit_set = {m.file_id for g in groups for m in g.members}
    for idx, g in enumerate(groups, start=1):
        g.id = f"G{idx:04d}"

    files_scanned = sum(1 for _mid, _ap, norm in prepped if norm)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary: Dict[str, Any] = {
        "total_groups": len(groups),
        "largest_group": (max((len(g.members) for g in groups), default=0) or None),
        "files_considered": len(prepped),
        "files_scanned": files_scanned,
        "files_missing": missing,
        "files_generated_skipped": generated_skipped,
        "params": {
            "min_tokens": min_tokens,
            "normalize_idents": normalize_idents,
            "allow_within_file": allow_within_file,
            "min_span_tokens": min_span_tokens,
            "max_groups": max_groups,
            "min_lines": min_lines,
            "include_headers": include_headers,
            "include_boilerplate": include_boilerplate,
            "merge_windows": merge_windows,
            "near_miss": near_miss_enabled,
            "near_miss_seed_lines": _NEAR_SEED_LINES,
            "near_miss_max_gap_lines": _NEAR_MAX_GAP,
            "near_miss_min_similarity": _NEAR_MIN_SIMILARITY,
        },
        "groups_by_match": dict(sorted(Counter(g.match for g in groups).items())),
        "diagnostics": {
            "strict": {
                "total_windows": stats.total_windows,
                "multi_hit_windows": stats.multi_hit_windows,
                "cross_file_windows": stats.cross_file_windows,
                "kept_windows": stats.kept_windows,
            },
            "near_miss_groups": len(near),
            "candidate_groups_before_suppression": len(candidates),
            "overlap_windows_merged": merged_window_count,
            "suppressed_headers": suppressed_headers,
            "suppressed_boilerplate": suppressed_boilerplate,
            "deduplicated_groups": len(unsuppressed) - len(dedup),
        },
    }

    _p("files_scanned:", files_scanned)
    _p("groups_found:", len(groups))
    _p(
        "cleanup:",
        f"merged_windows={merged_window_count}",
        f"suppressed_headers={suppressed_headers}",
        f"suppressed_boilerplate={suppressed_boilerplate}",
    )
    _p("END --- Duplicate Code Analysis")

    return DuplicateCodeReport(
        version="3",
        generated_at=now,
        groups=groups,
        files_with_clones=len(file_hit_set),
        summary=summary,
    )
