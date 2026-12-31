# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/go_beego.py
"""
Beego comment-annotation routing and namespaces (FW-28, campaign
PVIZ-FRAMEWORK-20261020, pass F08). `web.Router(path, &C{}, "get:M")` stays
with the F02 imperative adapter (go_adapter); this module adds the Beego
forms whose routes are NOT call arguments:

  web.Include(&C{}) / web.NSInclude(&C{})
      Beego reads `// @router <path> [<verbs>]` doc comments of C's methods
      (normally via the generated routers/commentsRouter_*.go). goextract
      emits no comments: a bounded scan of the Go source of C's package
      directory (module-relative import path; external packages are not
      scanned) finds `func (<r> *C) M(` declarations and their directly
      preceding `//` comment block. One ROUTE_HANDLER per (annotation,
      verb); no verb list = GET, as Beego's comment parser defaults it
      (server/web/parser.go: `pc.methods = []string{"get"}`). Target = `<file>#C.M`.
  web.NewNamespace(p, ..) / web.NSNamespace(p, ..)
      prefix tree, linked through the nested call arguments' (line, col);
      a root namespace is effective when `web.AddNamespace(ns)` receives
      it (same caller, `ns` assigned from that NewNamespace) -- otherwise
      its routes are PARTIAL (`namespace_added: false`).
  web.NSRouter(p, &C{}, "get:M;post:N" / "get,post:M")
      one route per verb of every mapping; target C.M when C's package
      declares that method, else UNRESOLVED string_target_unmatched.
  Controller lifecycle
      every in-module controller type used by a Beego route that declares
      `Prepare` / `Finish` -> LIFECYCLE_HOOK (phase prepare before the
      action / finish after it) + FRAMEWORK_LIFECYCLE.

Registrar proof: the call's own `external_symbol` (go/types spelling of
`github.com/beego/beego/v2/server/web.<F>`) from the Go call graph, exactly
as go_adapter. Not modelled: AutoRouter / AutoPrefix conventions, filters
(InsertFilter), multi-mapping `web.Router` strings (go_adapter keeps one
UNRESOLVED-target route), generated commentsRouter files as a source.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

ADAPTER = "go.beego@1"
_INPUTS = ("goextract.calls", "go.call_graph", "go.source_text")
WEB = ("github.com/beego/beego/v2/server/web", "github.com/astaxie/beego")
_LIFECYCLE = {"Prepare": ("prepare", 1), "Finish": ("finish", 9)}
_ROUTER_RE = re.compile(r"@router\s+(\S+)(?:\s*\[([^\]]*)\])?")


def _leaf(registrar: Optional[str]) -> Optional[str]:
    if not registrar:
        return None
    for w in WEB:
        if registrar.startswith(w + "."):
            return registrar[len(w) + 1:]
    return None


def go_beego(*, idx: Any, bp: Any, repo_root: Path, module_path: Optional[str], calls: Sequence[Any] = (),
             detection: Any = None, **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer.framework.go_adapter import _caller_symbol, _GoFacts, _registrar_of, _type_ref
    from analyzer.framework.imperative import DYN, join_path, route_join
    from analyzer_store.call_graph_types import make_symbol_id

    facts = _GoFacts(idx=idx, bp=bp, repo_root=repo_root)

    def detected(rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file("beego", rel, "go"))

    if not any(detected(r) for r in facts.files):
        return {}
    first: Dict[Tuple[str, int, str, str, str], List[Any]] = {}
    for rc in calls or ():
        first.setdefault((rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or ""),
                          str(rc.receiver or "")), []).append(rc)

    def leaf_of(rel: str, rec: Mapping[str, Any]) -> Optional[str]:
        csym, _ = _caller_symbol(rel, rec)
        hits = first.get((rel, int(rec.get("line") or 0), csym, str(rec.get("name") or ""),
                          str(rec.get("qualifier") or "")))
        return _leaf(_registrar_of(hits[0])) if hits and len(hits) == 1 else None

    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    texts: Dict[str, str] = {}

    def text(rel: str) -> str:
        if rel not in texts:
            try:
                texts[rel] = (Path(repo_root) / rel).read_text(encoding="utf-8", errors="replace")
            except Exception as _exc:
                swallowed("analyzer/framework/go_beego:text", _exc)
                texts[rel] = ""
        return texts[rel]

    def pkg_dir(rel: str, q: str) -> Optional[str]:
        if not q:
            return str(PurePosixPath(rel).parent)
        spec = facts.imports.get(rel, {}).get(q)
        if not spec or not module_path:
            return None
        if spec == module_path:
            return "."
        if spec.startswith(module_path + "/"):
            return spec[len(module_path) + 1:]
        return None

    methods_cache: Dict[Tuple[str, str], Dict[str, Tuple[str, int, List[str]]]] = {}

    def controller(dir_: str, tname: str) -> Dict[str, Tuple[str, int, List[str]]]:
        """method -> (file, line, preceding comment lines) of `tname` in dir_."""
        key = (dir_, tname)
        if key not in methods_cache:
            out: Dict[str, Tuple[str, int, List[str]]] = {}
            rx = re.compile(r"^func\s*\(\s*\w*\s*\*?\s*" + re.escape(tname) + r"\s*\)\s*([A-Za-z_]\w*)\s*\(", re.M)
            for rel in sorted(facts.files):
                if str(PurePosixPath(rel).parent) != (dir_ if dir_ != "" else ".") or rel.endswith("_test.go"):
                    continue
                t = text(rel)
                lines = t.split("\n")
                for m in rx.finditer(t):
                    ln = t.count("\n", 0, m.start())
                    com: List[str] = []
                    j = ln - 1
                    while j >= 0 and lines[j].strip().startswith("//"):
                        com.insert(0, lines[j].strip()[2:].strip())
                        j -= 1
                    out.setdefault(m.group(1), (rel, ln + 1, com))
            methods_cache[key] = out
        return methods_cache[key]

    def type_file(dir_: str, tname: str) -> Optional[str]:
        rx = re.compile(r"^type\s+" + re.escape(tname) + r"\s+struct\b", re.M)
        for rel in sorted(facts.files):
            if str(PurePosixPath(rel).parent) == (dir_ if dir_ != "" else ".") and rx.search(text(rel)):
                return rel
        return None

    # ---- records, namespace tree ------------------------------------------------------------
    recs: List[Tuple[str, Mapping[str, Any], str]] = []
    by_pos: Dict[Tuple[str, int, int], Tuple[Mapping[str, Any], str]] = {}
    for rel in sorted(facts.files):
        if not detected(rel):
            continue
        for rec in getattr(facts.files[rel], "calls", None) or ():
            if not isinstance(rec, Mapping):
                continue
            lf = leaf_of(rel, rec)
            if lf in ("Include", "NSInclude", "NewNamespace", "NSNamespace", "NSRouter", "AddNamespace", "Router"):
                recs.append((rel, rec, lf))
                by_pos[(rel, int(rec.get("line") or 0), int(rec.get("col") or 0))] = (rec, lf)
    parent: Dict[Tuple[str, int, int], Tuple[str, int, int]] = {}
    for rel, rec, lf in recs:
        if lf not in ("NewNamespace", "NSNamespace"):
            continue
        me = (rel, int(rec.get("line") or 0), int(rec.get("col") or 0))
        for a in rec.get("args") or ():
            if isinstance(a, Mapping) and a.get("kind") == "call":
                parent[(rel, int(a.get("line") or 0), int(a.get("col") or 0))] = me
    added: set = set()
    for rel, rec, lf in recs:
        if lf != "AddNamespace":
            continue
        for a in rec.get("args") or ():
            if isinstance(a, Mapping) and a.get("kind") == "ident" and a.get("local"):
                for rel2, rec2, lf2 in recs:
                    if rel2 == rel and lf2 == "NewNamespace" and rec2.get("caller_name") == rec.get("caller_name") \
                            and str(rec2.get("assigned_to") or "") == str(a.get("name")):
                        added.add((rel2, int(rec2.get("line") or 0), int(rec2.get("col") or 0)))
            elif isinstance(a, Mapping) and a.get("kind") == "call":
                added.add((rel, int(a.get("line") or 0), int(a.get("col") or 0)))

    def chain(rel: str, rec: Mapping[str, Any]) -> Tuple[List[str], bool, Optional[bool]]:
        """(prefixes outermost first, all literal, namespace added?) of a record."""
        cur = (rel, int(rec.get("line") or 0), int(rec.get("col") or 0))
        pieces: List[str] = []
        exact = True
        root_added: Optional[bool] = None
        seen: set = set()
        while cur in parent and cur not in seen:
            seen.add(cur)
            cur = parent[cur]
            prec, plf = by_pos.get(cur, ({}, ""))
            a0 = next((a for a in prec.get("args") or () if isinstance(a, Mapping) and a.get("index") == 0), None)
            if isinstance(a0, Mapping) and a0.get("kind") in ("string", "const_ref") and a0.get("value") is not None:
                pieces.insert(0, str(a0["value"]))
            else:
                pieces.insert(0, DYN)
                exact = False
            if plf == "NewNamespace":
                root_added = cur in added
        return pieces, exact, root_added

    controllers_used: Dict[Tuple[str, str], str] = {}     # (dir, type) -> first route id file

    def route(rel: str, rec: Mapping[str, Any], lf: str, *, method: str, local: str, local_exact: bool,
              target: Dict[str, Any], mechanism: str, rule: str, extra: Optional[Mapping[str, Any]] = None) -> None:
        pieces, exact, root_added = chain(rel, rec)
        exact = exact and local_exact and root_added is not False
        full = join_path(*(pieces + [local]))
        r: Dict[str, Any] = {"protocol": "http", "method": method, "path": full,
                             "path_status": ff.EXACT if exact else ff.PARTIAL, "local_path": local,
                             "join": route_join(method, full, exact)}
        if pieces:
            r["namespace_prefixes"] = pieces
        if root_added is not None:
            r["namespace_added"] = root_added
        csym, _ = _caller_symbol(rel, rec)
        attrs: Dict[str, Any] = {"route": r}
        attrs.update(extra or {})
        regs.append(ff.make_registration(
            framework="beego", language="go", kind="ROUTE_HANDLER", mechanism=mechanism,
            site={"file": rel, "line": int(rec.get("line") or 0), "col": int(rec.get("col") or 0),
                  "caller_symbol": csym, "registrar": f"{WEB[0]}.{lf}"},
            target=target, adapter=ADAPTER, rule=rule, inputs=_INPUTS, attributes=attrs, registrar_leaf=lf))

    for rel, rec, lf in recs:
        if lf not in ("Include", "NSInclude", "NSRouter", "Router"):
            continue
        args = [a for a in rec.get("args") or () if isinstance(a, Mapping)]
        ctl_args = [a for a in args if a.get("kind") in ("addr_composite", "composite")]
        if lf == "NSRouter" or lf == "Router":
            ctl_args = ctl_args[:1]
        for ca in ctl_args:
            tr = _type_ref(str(ca.get("type") or ""), facts.imports.get(rel, {}))
            dir_ = pkg_dir(rel, tr[0]) if tr else None
            if tr is None or dir_ is None:
                diags.append({"framework": "beego", "language": "go", "kind": "ROUTE_HANDLER",
                              "status": ff.EXTERNAL if tr else ff.UNRESOLVED,
                              "reason": "external_unknown" if tr else "unsupported_form",
                              "site": {"file": rel, "line": int(rec.get("line") or 0)}, "raw": str(ca.get("type")),
                              "rule": f"beego.{lf}"})
                continue
            tname = tr[1]
            controllers_used.setdefault((dir_, tname), rel)
            if lf == "Router":
                continue          # routes: go_adapter (F02); lifecycle below
            meths = controller(dir_, tname)
            if lf == "NSRouter":
                a0 = args[0] if args else None
                local, lex = (str(a0.get("value")), True) if a0 and a0.get("kind") in ("string", "const_ref") \
                    and a0.get("value") is not None else (DYN, False)
                mp = next((a for a in args if a.get("index") == 2), None)
                mtext = str(mp.get("value") or "") if mp and mp.get("kind") in ("string", "const_ref") else ""
                if not mtext:
                    diags.append({"framework": "beego", "language": "go", "kind": "ROUTE_HANDLER",
                                  "status": ff.UNRESOLVED, "reason": "dynamic_expression",
                                  "site": {"file": rel, "line": int(rec.get("line") or 0)}, "raw": "NSRouter mapping",
                                  "rule": "beego.NSRouter"})
                    continue
                for part in [p for p in mtext.split(";") if p.strip()]:
                    verbs, _c, mname = part.rpartition(":")
                    mname = mname.strip()
                    hit = meths.get(mname)
                    tgt = ({"status": ff.EXACT, "symbol": make_symbol_id(hit[0], qualifier_chain=[tname], name=mname),
                            "reason": "beego_mapping_method"} if hit else
                           {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": f"{tname}.{mname}"})
                    for v in [x.strip() for x in (verbs or "*").split(",") if x.strip()]:
                        route(rel, rec, lf, method="*" if v == "*" else v.upper(), local=local, local_exact=lex,
                              target=tgt, mechanism="imperative_call", rule="beego.NSRouter",
                              extra={"mapping": part.strip()})
                continue
            for mname, (mfile, mline, com) in sorted(meths.items()):
                for c in com:
                    m = _ROUTER_RE.search(c)
                    if not m:
                        continue
                    verbs = [x.strip().upper() for x in (m.group(2) or "").split(",") if x.strip()] or ["GET"]
                    for v in verbs:
                        route(rel, rec, lf, method=v, local=m.group(1), local_exact=True,
                              target={"status": ff.EXACT, "symbol": make_symbol_id(mfile, qualifier_chain=[tname], name=mname),
                                      "reason": "beego_router_annotation"},
                              mechanism="annotation", rule=f"beego.{lf}.router_comment",
                              extra={"annotation": {"file": mfile, "line": mline, "text": c[:160]}})
    # ---- controller lifecycle ------------------------------------------------------------------
    for (dir_, tname), _rel in sorted(controllers_used.items()):
        meths = controller(dir_, tname)
        tf = type_file(dir_, tname)
        if tf is None:
            continue
        owner = make_symbol_id(tf, name=tname)
        for mname, (phase, rank) in _LIFECYCLE.items():
            if mname not in meths:
                continue
            msym = make_symbol_id(meths[mname][0], qualifier_chain=[tname], name=mname)
            regs.append(ff.make_registration(
                framework="beego", language="go", kind="LIFECYCLE_HOOK", mechanism="type_contract",
                site={"file": tf, "caller_symbol": owner, "registrar": f"{WEB[0]}.ControllerInterface"},
                target={"status": ff.EXACT, "symbol": msym, "reason": "go_contract_method"}, adapter=ADAPTER,
                rule="beego.controller_lifecycle", inputs=_INPUTS,
                attributes={"lifecycle": {"phase": phase, "rank": rank, "owner": owner,
                                          "contract": f"{WEB[0]}.ControllerInterface"}},
                registrar_leaf=mname))
            rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": owner, "dst": msym, "status": ff.EXACT,
                         "framework": "beego", "language": "go", "order": rank, "order_status": ff.EXACT,
                         "attributes": {"phase": phase}})
    return {"registrations": regs, "relations": rels, "diagnostics": diags}
