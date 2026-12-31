# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/rust/std_pack.py
"""Rust standard-library signature pack (accuracy overhaul phase 1, layer L2).

What the call graph needs from `core` / `alloc` / `std` to follow a value through std calls: for every std type,
the methods its inherent and trait impls declare, their DECLARED return types, the impls' associated types
(`Deref::Target`, `Iterator::Item`) and the traits' default methods; plus type aliases (`io::Result<T>`).

Built ONCE at image build time from our own toolchain's `rust-src` with our own parser (`rustparser_cli`, the same
one that reads repositories) -- no code of the analysed repository and nothing from the network is involved:

    python -m analyzer.rust.std_pack build <rust library dir> <out.json.gz> [rustparser_cli]

Read at analysis time (`load_pack`, path from PVIZ_RUST_STD_PACK, else the image default); a missing pack makes
every lookup answer "unknown", which leaves the call graph exactly as it was without one.

Type ids: every std type a signature names is qualified at build time to `<crate>::<module path>::<Name>`
(`alloc::vec::Vec`, `core::option::Option`), the declaration the name most plausibly means from the declaring
file's module (longest common module prefix). Primitive types keep their names (`u8`, `str`, `bool`), a slice /
array is `[]`, a tuple `()`, generic parameters and `Self` stay as written.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import gzip
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

PACK_VERSION = 2
DEFAULT_PACK_PATH = "/opt/pviz-ref/packs/rust-std.json.gz"

PRIMITIVES = frozenset({
    "u8", "u16", "u32", "u64", "u128", "usize", "i8", "i16", "i32", "i64", "i128", "isize",
    "f32", "f64", "bool", "char", "str",
})
_CRATES = ("core", "alloc", "std")
# The std prelude's type and trait names (Rust 2021): what a bare name means when nothing else declares or imports it.
PRELUDE = {
    "Option": "core::option::Option", "Result": "core::result::Result", "Vec": "alloc::vec::Vec",
    "String": "alloc::string::String", "Box": "alloc::boxed::Box", "Iterator": "core::iter::traits::iterator::Iterator",
    "IntoIterator": "core::iter::traits::collect::IntoIterator", "ToString": "alloc::string::ToString",
    "ToOwned": "alloc::borrow::ToOwned", "Clone": "core::clone::Clone", "Default": "core::default::Default",
    "Drop": "core::ops::drop::Drop", "AsRef": "core::convert::AsRef", "AsMut": "core::convert::AsMut",
    "From": "core::convert::From", "Into": "core::convert::Into", "TryFrom": "core::convert::TryFrom",
    "TryInto": "core::convert::TryInto", "FromIterator": "core::iter::traits::collect::FromIterator",
    "Extend": "core::iter::traits::collect::Extend", "DoubleEndedIterator": "core::iter::traits::double_ended::DoubleEndedIterator",
    "ExactSizeIterator": "core::iter::traits::exact_size::ExactSizeIterator", "PartialEq": "core::cmp::PartialEq",
    "Eq": "core::cmp::Eq", "PartialOrd": "core::cmp::PartialOrd", "Ord": "core::cmp::Ord",
}

# ---------------------------------------------------------------------------------------------------------------
# Type text -> Ty.  Ty = (head, args, assoc): head is a path ("alloc::vec::Vec", "T", "Self::Item"), "[]" (slice /
# array), "()" (tuple / unit), "impl" (impl / dyn Trait: args[0] is the trait, assoc its `Item = X` bindings), or
# "<proj>" (`<X as Trait>::Name`: args = (X, Trait), assoc = (("name", Name),)). References are stripped; raw
# pointers, fn pointers and `!` parse as None (no evidence).
# ---------------------------------------------------------------------------------------------------------------

Ty = Tuple[str, Tuple["Ty", ...], Tuple[Tuple[str, "Ty"], ...]]

_TOKEN = re.compile(r"\s*(?:('[A-Za-z_][A-Za-z0-9_]*)|([A-Za-z_][A-Za-z0-9_]*)|(::|->|[<>(),\[\];&*!=:{}+?#.\-]|\d+))")


def _tokens(text: str) -> List[str]:
    out: List[str] = []
    pos, n = 0, len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos].isspace():
                pos += 1
                continue
            out.append(text[pos])
            pos += 1
            continue
        out.append(m.group(1) or m.group(2) or m.group(3))
        pos = m.end()
    return out


class _P:
    __slots__ = ("t", "i")

    def __init__(self, toks: List[str]) -> None:
        self.t, self.i = toks, 0

    def peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.t[j] if j < len(self.t) else ""

    def eat(self, tok: str) -> bool:
        if self.peek() == tok:
            self.i += 1
            return True
        return False

    def skip_balanced(self, open_: str, close: str) -> None:
        depth = 0
        while self.i < len(self.t):
            tok = self.t[self.i]
            self.i += 1
            if tok == open_:
                depth += 1
            elif tok == close:
                depth -= 1
                if depth <= 0:
                    return


def _parse_ty(p: _P) -> Optional[Ty]:
    tok = p.peek()
    if tok == "&":
        p.i += 1
        if p.peek().startswith("'"):
            p.i += 1
        p.eat("mut")
        return _parse_ty(p)
    if tok in ("*", "!") or tok in ("fn", "unsafe", "extern"):
        _skip_type(p)
        return None
    if tok == "(":
        p.i += 1
        elems: List[Ty] = []
        ok = True
        while p.peek() and p.peek() != ")":
            e = _parse_ty(p)
            if e is None:
                ok = False
                _skip_to(p, (",", ")"))
            else:
                elems.append(e)
            if not p.eat(","):
                break
        p.eat(")")
        return ("()", tuple(elems), ()) if ok else None
    if tok == "[":
        p.i += 1
        inner = _parse_ty(p)
        if p.eat(";"):
            _skip_to(p, ("]",))
        p.eat("]")
        return ("[]", (inner,), ()) if inner is not None else None
    if tok in ("impl", "dyn"):
        p.i += 1
        bound = _parse_bound(p)
        while p.eat("+"):
            if p.peek().startswith("'"):
                p.i += 1
            else:
                other = _parse_bound(p)
                if bound is None:
                    bound = other
        return bound
    if tok == "<":
        # `<X as Trait>::Name`
        p.i += 1
        inner = _parse_ty(p)
        trait: Optional[Ty] = None
        if p.eat("as"):
            trait = _parse_path(p)
        _skip_to(p, (">",))
        p.eat(">")
        if p.eat("::") and re.match(r"^[A-Za-z_]", p.peek()):
            name = p.peek()
            p.i += 1
            if inner is None:
                return None
            return ("<proj>", (inner,) + ((trait,) if trait else ()), (("name", (name, (), ())),))
        return None
    if tok == "dyn":
        p.i += 1
    if re.match(r"^[A-Za-z_]", tok or ""):
        return _parse_path(p)
    return None


def _parse_bound(p: _P) -> Optional[Ty]:
    if p.eat("?"):
        _parse_path(p)
        return None
    if p.peek() == "(":
        p.skip_balanced("(", ")")
        return None
    if p.peek().startswith("'"):
        p.i += 1
        return None
    path = _parse_path(p)
    if path is None:
        return None
    return ("impl", ((path[0], path[1], ()),), path[2])


def _skip_type(p: _P) -> None:
    _skip_to(p, (",", ">", ")", "]", ";", "=", "{"))


def _skip_to(p: _P, stops: Sequence[str]) -> None:
    depth = 0
    while p.i < len(p.t):
        tok = p.t[p.i]
        if depth == 0 and tok in stops:
            return
        if tok in ("<", "(", "["):
            depth += 1
        elif tok in (">", ")", "]"):
            if depth == 0:
                return
            depth -= 1
        p.i += 1


def _parse_path(p: _P) -> Optional[Ty]:
    segs: List[str] = []
    args: Tuple[Ty, ...] = ()
    assoc: List[Tuple[str, Ty]] = []
    p.eat("::")
    while True:
        tok = p.peek()
        if not re.match(r"^[A-Za-z_]", tok or ""):
            break
        segs.append(tok)
        p.i += 1
        if p.peek() == "::" and p.peek(1) == "<":
            p.i += 1
        if p.peek() == "<":
            args, assoc = _parse_args(p)
        elif p.peek() == "(" and segs[-1] in ("Fn", "FnMut", "FnOnce"):
            p.skip_balanced("(", ")")
            if p.eat("->"):
                ret = _parse_ty(p)
                if ret is not None:
                    assoc = [("Output", ret)]
            args = ()
        if p.peek() == "::" and re.match(r"^[A-Za-z_]", p.peek(1) or ""):
            p.i += 1
            args, assoc = (), []
            continue
        break
    if not segs:
        return None
    return ("::".join(segs), args, tuple(assoc))


def _parse_args(p: _P) -> Tuple[Tuple[Ty, ...], List[Tuple[str, Ty]]]:
    p.eat("<")
    args: List[Ty] = []
    assoc: List[Tuple[str, Ty]] = []
    while p.peek() and p.peek() != ">":
        tok = p.peek()
        if tok.startswith("'"):
            p.i += 1
        elif tok == "{" or tok.isdigit() or tok == "-":
            _skip_to(p, (",", ">"))
        elif re.match(r"^[A-Za-z_]", tok) and p.peek(1) == "=" :
            p.i += 2
            v = _parse_ty(p)
            if v is not None:
                assoc.append((tok, v))
            else:
                _skip_type(p)
        elif re.match(r"^[A-Za-z_]", tok) and p.peek(1) == ":" and p.peek(2) != ":":
            _skip_to(p, (",", ">"))  # `T: Bound` in a generics list read as args: no type
        else:
            a = _parse_ty(p)
            if a is None:
                _skip_type(p)
                args.append(("?", (), ()))
            else:
                args.append(a)
        if not p.eat(","):
            break
    p.eat(">")
    return tuple(args), assoc


@lru_cache(maxsize=65536)
def parse_type(text: str) -> Optional[Ty]:
    """A written Rust type (any spacing) as a Ty; None when it carries no usable evidence."""
    text = str(text or "").strip()
    if not text:
        return None
    p = _P(_tokens(text))
    try:
        ty = _parse_ty(p)
    except RecursionError:  # pragma: no cover - pathological nesting
        return None
    return ty


def render(ty: Optional[Ty]) -> str:
    """A Ty back to compact text (stable: the pack stores types this way)."""
    if ty is None:
        return "?"
    head, args, assoc = ty
    if head == "[]":
        return f"[{render(args[0])}]" if args else "[?]"
    if head == "()":
        return "(" + ",".join(render(a) for a in args) + ("," if len(args) == 1 else "") + ")"
    if head == "impl":
        inner = args[0] if args else ("?", (), ())
        return "impl " + render((inner[0], inner[1], assoc))
    if head == "<proj>":
        name = assoc[0][1][0] if assoc else "?"
        trait = f" as {render(args[1])}" if len(args) > 1 else ""
        return f"<{render(args[0])}{trait}>::{name}"
    parts = [render(a) for a in args] + [f"{k}={render(v)}" for k, v in assoc]
    return head + (f"<{','.join(parts)}>" if parts else "")


def generic_names(generics: Optional[str]) -> List[str]:
    """Type-parameter names of a `< T : X , 'a , const N : usize >` text, in order."""
    text = str(generics or "").strip()
    if not text.startswith("<"):
        return []
    body = text[1:-1] if text.endswith(">") else text[1:]
    out: List[str] = []
    depth, cur = 0, []
    parts: List[str] = []
    for ch in body:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    for prm in parts:
        words = prm.split()
        if not words or words[0].startswith("'") or words[0] == "const":
            continue
        name = words[0].split(":", 1)[0].split("=", 1)[0]
        if name.isidentifier():
            out.append(name)
    return out


def _ret_of_sig(sig: str) -> Optional[str]:
    """The return type text of a `fn name (...) -> Ret where ...` signature text."""
    toks = _tokens(sig)
    depth = 0
    for i, tok in enumerate(toks):
        if tok in ("(", "<", "["):
            depth += 1
        elif tok in (")", ">", "]"):
            depth -= 1
        elif tok == "->" and depth == 0:
            rest = toks[i + 1:]
            if "where" in rest:
                rest = rest[: rest.index("where")]
            return " ".join(rest)
    return None


def _has_self(sig: str) -> bool:
    m = re.search(r"\(\s*(&\s*('?\w+\s*)?)?(mut\s+)?self\b", sig or "")
    return m is not None


# ---------------------------------------------------------------------------------------------------------------
# Building the pack (image build time)
# ---------------------------------------------------------------------------------------------------------------

def _module_of(rel: str) -> Tuple[str, ...]:
    """`alloc/src/vec/mod.rs` -> ("alloc", "vec"); `core/src/option.rs` -> ("core", "option")."""
    parts = rel.replace("\\", "/").split("/")
    crate = parts[0]
    rest = parts[2:] if len(parts) > 2 and parts[1] == "src" else parts[1:]
    if not rest:
        return (crate,)
    last = rest[-1][:-3] if rest[-1].endswith(".rs") else rest[-1]
    mods = rest[:-1] + ([] if last in ("mod", "lib") else [last])
    return (crate,) + tuple(mods)


def _imports(parsed: Mapping) -> Dict[str, Tuple[str, ...]]:
    """A file's module-scope `use` imports: visible name -> the imported path's segments."""
    out: Dict[str, Tuple[str, ...]] = {}
    for u in parsed.get("use_statements") or ():
        if u.get("in_fn") or u.get("is_glob"):
            continue
        segs = tuple(s for s in str(u.get("path") or "").replace(" ", "").split("::") if s)
        if not segs:
            continue
        name = str(u.get("alias") or segs[-1])
        if name not in ("_", "self"):
            out[name] = segs
    return out


def _qualifier(decls: Mapping[str, List[Tuple[Tuple[str, ...], str]]]):
    """A function (path, module, generic params, imports) -> qualified id or the path unchanged. A name means, in
    order: a declaration of the same module, what the file imports by that name, the prelude, else the declaration
    with the longest common module prefix."""
    def best(name: str, module: Tuple[str, ...], hint: Tuple[str, ...]) -> Optional[str]:
        cands = decls.get(name)
        if not cands:
            return None
        same = [c for c in cands if c[0] == module]
        if len(same) == 1 and not hint:
            return "::".join(same[0][0] + (name,))
        def score(c: Tuple[Tuple[str, ...], str]) -> Tuple[int, int, int, int]:
            cmod = c[0]
            pref = 0
            for a, b in zip(cmod, module):
                if a != b:
                    break
                pref += 1
            hint_hits = sum(1 for h in hint if h in cmod)
            return (hint_hits, pref, int(c[1] == "pub"), -len(cmod))
        top = max(cands, key=score)
        return "::".join(top[0] + (name,))

    def qualify(path: str, module: Tuple[str, ...], params: Set[str],
                imports: Optional[Mapping[str, Tuple[str, ...]]] = None) -> str:
        segs = path.split("::")
        if path in params or segs[0] in ("Self",) or path in PRIMITIVES:
            return path
        if segs[0] in params:  # `T::Item`: a projection on a generic parameter
            return path
        name = segs[-1]
        imp = (imports or {}).get(segs[0])
        if imp is not None:
            # `use crate::sync::Mutex;` / `use super::Iter;` / `use io::Result` (an imported module, then the rest)
            full = imp + tuple(segs[1:])
            name = full[-1]
            hint = tuple(s for s in full[:-1] if s not in ("crate", "self", "super", "std", "core", "alloc"))
            q = best(name, module, hint)
            if q:
                return q
        if len(segs) == 1:
            same = [c for c in decls.get(name, ()) if c[0] == module]
            if len(same) == 1:
                return "::".join(same[0][0] + (name,))
            if name in PRELUDE:
                return PRELUDE[name]
        hint = tuple(s for s in segs[:-1] if s not in ("crate", "self", "super", "std", "core", "alloc"))
        q = best(name, module, hint)
        return q or path
    return qualify


def _qualify_ty(ty: Optional[Ty], q, module: Tuple[str, ...], params: Set[str]) -> Optional[Ty]:
    if ty is None:
        return None
    head, args, assoc = ty
    if head not in ("[]", "()", "impl", "<proj>", "?"):
        head = q(head, module, params)
    return (
        head,
        tuple(_qualify_ty(a, q, module, params) or ("?", (), ()) for a in args),
        tuple((k, _qualify_ty(v, q, module, params) or ("?", (), ())) for k, v in assoc),
    )


def _q(text: Optional[str], q, module: Tuple[str, ...], params: Set[str]) -> Optional[str]:
    ty = parse_type(text or "")
    if ty is None:
        return None
    return render(_qualify_ty(ty, q, module, params))


def decls_from_pack(data: Mapping) -> Dict[str, List[Tuple[Tuple[str, ...], str]]]:
    """Declarations (simple name -> [(module path, "pub")]) of an already-built pack, so another source tree's
    signatures (`use std::collections::HashMap` in a dependency crate) qualify against them."""
    out: Dict[str, List[Tuple[Tuple[str, ...], str]]] = {}
    for tid in list((data.get("types") or {}).keys()) + list((data.get("traits") or {}).keys()):
        *mod, name = tid.split("::")
        out.setdefault(name, []).append((tuple(mod), "pub"))
    return out


def build_pack(library: Path, cli: str, crates: Optional[Sequence[str]] = None,
               crate_names: Optional[Mapping[str, str]] = None,
               extra_decls: Optional[Mapping[str, List[Tuple[Tuple[str, ...], str]]]] = None) -> dict:
    """Run `cli` over the sources under `library/<crate>/src` and fold the signatures into a pack. By default the
    std crates (core / alloc / std); for fetched dependencies `crates` are the directories (`regex-1.10.6`),
    `crate_names` maps each to its crate identifier (`regex`) and `extra_decls` are the std pack's declarations."""
    files: List[Tuple[str, dict]] = []
    failed = 0
    for crate in (crates or _CRATES):
        root = library / crate / "src"
        for f in sorted(root.rglob("*.rs")):
            rel = f.relative_to(library).as_posix()
            if crate_names and crate in crate_names:
                rel = crate_names[crate] + rel[len(crate):]
            try:
                raw = subprocess.run([cli, str(f)], capture_output=True, timeout=120, check=False).stdout
                parsed = json.loads(raw.decode("utf-8", "replace"))
            except Exception as _exc:
                swallowed("analyzer/rust/std_pack:build_pack", _exc)
                failed += 1
                continue
            if not parsed.get("ok"):
                failed += 1
                continue
            files.append((rel, parsed))
    # declarations: simple name -> [(module path, "pub"/"")]
    decls: Dict[str, List[Tuple[Tuple[str, ...], str]]] = {k: list(v) for k, v in (extra_decls or {}).items()}
    for rel, parsed in files:
        module = _module_of(rel)
        for kind in ("structs", "enums", "traits", "type_aliases"):
            for item in parsed.get(kind) or ():
                if item.get("in_fn") or not item.get("name"):
                    continue
                mod = module + tuple(item.get("lexical_module_path") or ())
                decls.setdefault(item["name"], []).append((mod, "pub" if item.get("is_pub") else ""))
    qualify = _qualifier(decls)
    types: Dict[str, dict] = {}
    traits: Dict[str, dict] = {}
    impls: List[dict] = []
    for rel, parsed in files:
        module = _module_of(rel)
        imports = _imports(parsed)
        q = lambda path, mod, params, _i=imports: qualify(path, mod, params, _i)  # noqa: E731
        for kind in ("structs", "enums"):
            for item in parsed.get(kind) or ():
                if item.get("in_fn") or not item.get("name"):
                    continue
                mod = module + tuple(item.get("lexical_module_path") or ())
                tid = "::".join(mod + (item["name"],))
                types.setdefault(tid, {"g": generic_names(item.get("generics"))})
        for item in parsed.get("type_aliases") or ():
            if item.get("in_fn") or not item.get("name"):
                continue
            mod = module + tuple(item.get("lexical_module_path") or ())
            tid = "::".join(mod + (item["name"],))
            g = generic_names(item.get("generics"))
            target = _q(item.get("ty") or item.get("target"), q, mod, set(g))
            if target:
                types.setdefault(tid, {"g": g, "alias": target})
        for tr in parsed.get("traits") or ():
            if tr.get("in_fn") or not tr.get("name"):
                continue
            mod = module + tuple(tr.get("lexical_module_path") or ())
            tid = "::".join(mod + (tr["name"],))
            methods: Dict[str, list] = {}
            for m in tr.get("methods") or ():
                sig = str(m.get("sig") or "")
                ret = _ret_of_sig(sig)
                mg = set(generic_names(_method_generics_text(sig)))
                methods[m["name"]] = [_q(ret, q, mod, mg) if ret else "()", bool(m.get("has_default")), _has_self(sig)]
            supers = [s for s in (_q(x, q, mod, set()) for x in tr.get("supertraits") or ()) if s]
            traits.setdefault(tid, {"m": methods, "super": supers})
        for im in parsed.get("impls") or ():
            if im.get("in_fn"):
                continue
            mod = module + tuple(im.get("lexical_module_path") or ())
            g = generic_names(im.get("generics"))
            gs = set(g)
            target = _q(im.get("target"), q, mod, gs)
            if not target:
                continue
            trait = _q(im.get("trait_name"), q, mod, gs) if im.get("trait_name") else None
            methods = {}
            for m in im.get("methods") or ():
                mg = gs | set(generic_names(m.get("generics")))
                ret = m.get("return_type")
                params = m.get("params") or []
                has_self = bool(params) and str(params[0].get("pat") or "").lstrip("&").strip().split()[-1:] == ["self"]
                methods[m["name"]] = [_q(ret, q, mod, mg) if ret else "()", has_self]
            assoc = {}
            for pair in im.get("assoc_types") or ():
                if len(pair) == 2:
                    a = _q(pair[1], q, mod, gs)
                    if a:
                        assoc[pair[0]] = a
            tty = parse_type(target)
            trty = parse_type(trait) if trait else None
            impls.append({
                "self": target, "trait": trait, "g": g, "m": methods, "assoc": assoc,
                # heads precomputed so loading the pack parses nothing
                "h": tty[0] if tty else "", "th": trty[0] if trty else "",
            })
    return {
        "v": PACK_VERSION, "files": len(files), "failed": failed,
        "types": types, "traits": traits, "impls": impls,
    }


_CRATE_DIR = re.compile(r"^(?P<name>.+?)-(?P<version>\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.+-]+)?)$")


def crate_ident(dirname: str) -> Optional[Tuple[str, str]]:
    """`regex-1.10.6` -> ("regex", "1.10.6"); None for a directory that is not `<name>-<version>`."""
    m = _CRATE_DIR.match(dirname)
    return (m.group("name"), m.group("version")) if m else None


def build_crate_packs(vendor: Path, cli: str, std_data: Mapping) -> Dict[str, dict]:
    """One pack per crate source directory under `vendor` (`cargo vendor --versioned-dirs` layout), keyed
    `name@version`. The sources are only parsed (the engine's own parser); nothing is built or run."""
    extra = decls_from_pack(std_data)
    out: Dict[str, dict] = {}
    for d in sorted(vendor.iterdir()):
        ident = crate_ident(d.name) if d.is_dir() and (d / "src").is_dir() else None
        if ident is None:
            continue
        name, version = ident
        pack = build_pack(vendor, cli, [d.name], {d.name: name.replace("-", "_")}, extra)
        pack["crate"], pack["version"] = name, version
        out[f"{name}@{version}"] = pack
    return out


def merge_packs(*packs: Mapping) -> dict:
    """The union of packs (ids are crate-qualified, so they do not collide)."""
    types: Dict[str, dict] = {}
    traits: Dict[str, dict] = {}
    impls: List[dict] = []
    for p in packs:
        types.update(p.get("types") or {})
        for k, v in (p.get("traits") or {}).items():
            traits.setdefault(k, v)
        impls.extend(p.get("impls") or ())
    return {"v": PACK_VERSION, "types": types, "traits": traits, "impls": impls}


def _method_generics_text(sig: str) -> str:
    m = re.search(r"\bfn\s+[A-Za-z_][A-Za-z0-9_]*\s*(<.*?>)\s*\(", sig or "")
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------------------------------------------
# Reading the pack (analysis time)
# ---------------------------------------------------------------------------------------------------------------

class StdPack:
    """Lookups over a loaded pack. Every answer is evidence or None ("not known")."""

    def __init__(self, data: Mapping) -> None:
        self.types: Mapping[str, dict] = data.get("types") or {}
        self.traits: Mapping[str, dict] = data.get("traits") or {}
        self.by_simple: Dict[str, List[str]] = {}
        for tid in list(self.types) + list(self.traits):
            self.by_simple.setdefault(tid.rsplit("::", 1)[-1], []).append(tid)
        # impls by the head of their self type ("alloc::vec::Vec", "[]", "str", "core::option::Option")
        self.impls: Dict[str, List[dict]] = {}
        self.trait_impls: Dict[str, Set[str]] = {}
        for im in data.get("impls") or ():
            head = im.get("h")
            if not head or head in im.get("g", ()):
                continue  # a blanket impl (`impl<T> Trait for T`): no type to key it by
            self.impls.setdefault(head, []).append(im)
            if im.get("th"):
                self.trait_impls.setdefault(head, set()).add(im["th"])

    # -- names ----------------------------------------------------------------------------------------------------

    def std_id(self, name: str) -> Optional[str]:
        """The pack id of a std type written by its simple or partial path (`HashMap`, `collections::HashMap`,
        `std::sync::Arc`); None when the pack does not know it or the name is ambiguous."""
        if name in self.types or name in self.traits:
            return name
        segs = [s for s in name.split("::") if s]
        if not segs:
            return None
        if len(segs) == 1 and segs[0] in PRELUDE:
            return PRELUDE[segs[0]]
        cands = self.by_simple.get(segs[-1]) or []
        if len(segs) > 1:
            hint = [s for s in segs[:-1] if s not in ("std", "core", "alloc")]
            narrowed = [c for c in cands if all(h in c.split("::") for h in hint)]
            if narrowed:
                cands = narrowed
        pub_ish = [c for c in cands if "::sys::" not in c and "::imp::" not in c and "::tests" not in c]
        cands = pub_ish or cands
        if len(cands) == 1:
            return cands[0]
        # the common prelude / collections types are declared once publicly; the rest is ambiguous
        return None

    def is_std_head(self, head: str) -> bool:
        return head in self.types or head in self.impls or head in PRIMITIVES or head == "[]"

    # -- types ----------------------------------------------------------------------------------------------------

    def expand_alias(self, ty: Ty, depth: int = 0) -> Ty:
        info = self.types.get(ty[0])
        if not info or "alias" not in info or depth > 4:
            return ty
        target = parse_type(info["alias"])
        if target is None:
            return ty
        env = {n: a for n, a in zip(info.get("g") or [], ty[1])}
        return self.expand_alias(subst(target, env, None), depth + 1)

    def assoc_of(self, ty: Ty, name: str) -> Optional[Ty]:
        """`<ty as _>::name`: the associated type an impl for ty's head declares (Deref::Target, Iterator::Item)."""
        if ty[0] == "impl":
            for k, v in ty[2]:
                if k == name:
                    return v
            return None
        for im in self.impls.get(ty[0], ()):
            val = (im.get("assoc") or {}).get(name)
            if val is None:
                continue
            env = unify(parse_type(im["self"]), ty, set(im.get("g") or ()))
            if env is None:
                continue
            got = parse_type(val)
            if got is not None:
                return subst(got, env, ty, self)
        if name == "Target" and not self.is_std_head(ty[0]) and ty[0] not in ("()", "?", "<proj>"):
            # references are stripped from every type here, so `Ptr::Target` of `Pin<&mut Foo>` reaches `Foo`
            # itself: a type the pack does not know derefs (as `&Foo`) to itself
            return ty
        return None

    def method(self, recv: Ty, name: str, max_deref: int = 4) -> Optional[Tuple[str, Optional[Ty], Ty]]:
        """The std method `name` a value of type `recv` calls: (declaring type or trait id, return type or None,
        the receiver type after auto-deref). None when no impl of recv (or what it derefs to) declares it."""
        # Method resolution as rustc does it for the traits a file normally has in scope: at each auto-deref step,
        # inherent methods, then methods of prelude traits; only when the whole deref chain has none, methods of
        # other traits (`io::Read`, `Borrow`: in scope only when imported, so they must not shadow a deref target's
        # inherent method -- `rc.borrow()` on an `Rc<RefCell<T>>` is RefCell's).
        chain: List[Ty] = []
        ty = self.expand_alias(recv)
        for _ in range(max_deref + 1):
            chain.append(ty)
            hit = self._method_on(ty, name, prelude_only=True)
            if hit is not None:
                return hit[0], hit[1], ty
            target = self.assoc_of(ty, "Target") if ty[0] != "impl" else None
            if target is None or target[0] == ty[0]:
                break
            ty = self.expand_alias(target)
            if not self.is_std_head(ty[0]) and ty[0] != "impl":
                break
        for ty in chain:
            hit = self._method_on(ty, name, prelude_only=False)
            if hit is not None:
                return hit[0], hit[1], ty
        return None

    def trait_declares(self, trait_id: str, name: str) -> bool:
        """Whether std trait `trait_id` (or a supertrait of it) declares method `name`."""
        return self._trait_method(trait_id, name, ("?", (), ()), ()) is not None

    def deref_chain(self, recv: Ty, max_deref: int = 4) -> List[Ty]:
        """recv, then what it derefs to, and so on (Arc<Mutex<Foo>> -> Mutex<Foo>)."""
        out = [self.expand_alias(recv)]
        for _ in range(max_deref):
            target = self.assoc_of(out[-1], "Target") if out[-1][0] != "impl" else None
            if target is None or target[0] == out[-1][0]:
                break
            out.append(self.expand_alias(target))
        return out

    def _method_on(self, ty: Ty, name: str, prelude_only: bool = False) -> Optional[Tuple[str, Optional[Ty]]]:
        if ty[0] == "impl":
            trait = ty[1][0][0] if ty[1] else ""
            tid = self.std_id(trait) if trait else None
            return self._trait_method(tid, name, ty, ()) if tid else None
        rets: List[Optional[Ty]] = []
        owner = None
        # inherent impls first (they shadow trait methods), then trait impls' own bodies
        for inherent in (True, False):
            for im in self.impls.get(ty[0], ()):
                if bool(im.get("trait")) == inherent:
                    continue
                if not inherent and prelude_only and im.get("th") not in self._PRELUDE_TRAIT_IDS:
                    continue
                m = (im.get("m") or {}).get(name)
                if m is None:
                    continue
                env = unify(parse_type(im["self"]), ty, set(im.get("g") or ()))
                if env is None:
                    continue
                ret = parse_type(m[0])
                rets.append(subst(ret, env, ty, self) if ret is not None else None)
                owner = owner or (im.get("trait") or ty[0])
            if rets:
                break
        if rets:
            first = rets[0]
            return (owner or ty[0]), (first if all(r == first for r in rets) else None)
        # a trait default (or required) method of a trait the type implements
        for tid in sorted(self._traits_of(ty[0])):
            if prelude_only and tid not in self._PRELUDE_TRAIT_IDS:
                continue
            got = self._trait_method(tid, name, ty, ())
            if got is not None:
                return got
        return None

    _PRELUDE_TRAIT_IDS = frozenset(PRELUDE.values())

    def _traits_of(self, head: str) -> Set[str]:
        out: Set[str] = set()
        todo = list(self.trait_impls.get(head, ()))
        while todo:
            t = todo.pop()
            if t in out:
                continue
            out.add(t)
            for s in (self.traits.get(t) or {}).get("super") or ():
                sty = parse_type(s)
                if sty is not None:
                    todo.append(sty[0])
        return out

    def _trait_method(self, tid: str, name: str, self_ty: Ty, seen: Tuple[str, ...]) -> Optional[Tuple[str, Optional[Ty]]]:
        info = self.traits.get(tid)
        if info is None or tid in seen:
            return None
        m = (info.get("m") or {}).get(name)
        if m is not None:
            ret = parse_type(m[0])
            return tid, (subst(ret, {}, self_ty, self) if ret is not None else None)
        for s in info.get("super") or ():
            sty = parse_type(s)
            if sty is not None:
                got = self._trait_method(sty[0], name, self_ty, seen + (tid,))
                if got is not None:
                    return got
        return None


def unify(pattern: Optional[Ty], ty: Ty, params: Set[str], env: Optional[Dict[str, Ty]] = None) -> Optional[Dict[str, Ty]]:
    """Bind the impl's generic parameters by matching its self type `pattern` against `ty`; None on a mismatch."""
    env = {} if env is None else env
    if pattern is None:
        return None
    phead, pargs, _ = pattern
    if phead in params and not pargs:
        if phead in env and env[phead] != ty and ty[0] != "?":
            return None
        env.setdefault(phead, ty)
        return env
    if ty[0] == "?":
        return env
    if phead != ty[0]:
        return None
    for pa, ta in zip(pargs, ty[1]):
        if unify(pa, ta, params, env) is None:
            return None
    return env


def subst(ty: Ty, env: Mapping[str, Ty], self_ty: Optional[Ty], pack: Optional[StdPack] = None, depth: int = 0) -> Optional[Ty]:
    """Replace generic parameters (env), `Self` and `Self::Name` / `<Self as _>::Name` projections (through the
    pack's impls of self_ty) in `ty`. A parameter left unbound stays as written (callers treat it as unknown)."""
    if depth > 12:
        return None
    head, args, assoc = ty
    if head == "Self" and self_ty is not None and not args:
        return self_ty
    if head.startswith("Self::") and self_ty is not None and pack is not None:
        return pack.assoc_of(self_ty, head.split("::", 1)[1])
    if head == "<proj>" and args and pack is not None:
        base = subst(args[0], env, self_ty, pack, depth + 1)
        name = assoc[0][1][0] if assoc else ""
        return pack.assoc_of(base, name) if base is not None and name else None
    if head in env and not args:
        return env[head]
    if "::" in head:
        first, _, rest = head.partition("::")
        if first in env and pack is not None:  # `I::Item`
            return pack.assoc_of(env[first], rest)
    new_args = []
    for a in args:
        s = subst(a, env, self_ty, pack, depth + 1)
        new_args.append(s if s is not None else ("?", (), ()))
    new_assoc = []
    for k, v in assoc:
        s = subst(v, env, self_ty, pack, depth + 1)
        new_assoc.append((k, s if s is not None else ("?", (), ())))
    return (head, tuple(new_args), tuple(new_assoc))


_LOADED: Dict[str, Optional[StdPack]] = {}


def load_pack(path: Optional[str] = None) -> Optional[StdPack]:
    """The pack at `path` (else PVIZ_RUST_STD_PACK, else the image default); None when absent or unreadable."""
    p = path or os.environ.get("PVIZ_RUST_STD_PACK") or DEFAULT_PACK_PATH
    if p in _LOADED:
        return _LOADED[p]
    pack: Optional[StdPack] = None
    try:
        with gzip.open(p, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("v") == PACK_VERSION:
            pack = StdPack(data)
    except Exception as _exc:
        swallowed("analyzer/rust/std_pack:load_pack", _exc)
        pack = None
    _LOADED[p] = pack
    return pack


def _read_pack_data(path: str) -> Optional[dict]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if data.get("v") == PACK_VERSION else None
    except Exception as _exc:
        swallowed("analyzer/rust/std_pack:_read_pack_data", _exc)
        return None


def load_pack_with_deps(deps_dir: Optional[str] = None, path: Optional[str] = None) -> Optional[StdPack]:
    """The std pack merged with the dependency packs (`*.json.gz`, one per crate@version) in `deps_dir` (else
    PVIZ_RUST_DEP_PACKS); the std pack alone when there are none. Cached per (directory, its pack names)."""
    base_path = path or os.environ.get("PVIZ_RUST_STD_PACK") or DEFAULT_PACK_PATH
    d = deps_dir or os.environ.get("PVIZ_RUST_DEP_PACKS") or ""
    names = tuple(sorted(f for f in os.listdir(d) if f.endswith(".json.gz"))) if d and os.path.isdir(d) else ()
    if not names:
        return load_pack(path)
    key = f"{base_path}|{d}|{','.join(names)}"
    if key in _LOADED:
        return _LOADED[key]
    base = _read_pack_data(base_path)
    pack: Optional[StdPack] = None
    if base is not None:
        extra = [x for x in (_read_pack_data(os.path.join(d, n)) for n in names) if x is not None]
        pack = StdPack(merge_packs(base, *extra))
    _LOADED[key] = pack
    return pack


def _main(argv: Sequence[str]) -> int:
    if len(argv) >= 4 and argv[0] == "build-deps":
        # build-deps <vendor dir> <std pack .json.gz> <out dir> [rustparser_cli]
        cli = argv[4] if len(argv) > 4 else os.environ.get("PVIZ_RUSTPARSER_BIN", "rustparser_cli")
        std_data = _read_pack_data(argv[2])
        if std_data is None:
            print("std pack unreadable", file=sys.stderr)
            return 1
        out_dir = Path(argv[3])
        out_dir.mkdir(parents=True, exist_ok=True)
        packs = build_crate_packs(Path(argv[1]), cli, std_data)
        for key, data in sorted(packs.items()):
            with gzip.open(out_dir / f"{key}.json.gz", "wt", encoding="utf-8", compresslevel=9) as fh:
                json.dump(data, fh, sort_keys=True, separators=(",", ":"))
        print(f"rust dependency packs: {len(packs)} crates -> {out_dir}")
        return 0 if packs else 1
    if len(argv) >= 3 and argv[0] == "build":
        cli = argv[3] if len(argv) > 3 else os.environ.get("PVIZ_RUSTPARSER_BIN", "rustparser_cli")
        data = build_pack(Path(argv[1]), cli)
        data["toolchain"] = os.environ.get("PVIZ_RUST_STD_TOOLCHAIN", "")
        out = Path(argv[2])
        out.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(out, "wt", encoding="utf-8", compresslevel=9) as fh:
            json.dump(data, fh, sort_keys=True, separators=(",", ":"))
        print(f"rust std pack: {data['files']} files ({data['failed']} unreadable), {len(data['types'])} types, "
              f"{len(data['traits'])} traits, {len(data['impls'])} impls -> {out}")
        return 0 if data["files"] else 1
    print(__doc__)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(_main(sys.argv[1:]))
