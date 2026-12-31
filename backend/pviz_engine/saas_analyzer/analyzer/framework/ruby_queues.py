# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ruby_queues.py
"""
Background jobs of Ruby files (2026-12-02; the model is analyzer/framework/queues.py).

  Sidekiq    `class HardWorker; include Sidekiq::Worker (or Sidekiq::Job); def perform(..)`;
             `HardWorker.perform_async(..)` / `perform_in` / `perform_at` / `perform_bulk`   -> job:sidekiq:<Class>
  ActiveJob  `class ReportJob < ApplicationJob` (or ActiveJob::Base, or another job class); `def perform(..)`;
             `ReportJob.perform_later(..)`                                                 -> job:activejob:<Class>

A worker is proven by the Ruby helper's ancestry facts (a direct `include` statement of the class body, the
written superclass); a producer by the constant it is called on, resolved to the one job class of the repository
with that name (`HardWorker` or `Jobs::HardWorker`). The consumer is the class's own `perform` method.
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

from analyzer.framework import crossruntime as xr
from analyzer.framework.queues import ADAPTER
from analyzer_store import framework_facts as ff

_INPUTS = ("rubyextract.calls", "rubyextract.ancestry")
_SIDEKIQ = {"Sidekiq::Worker", "Sidekiq::Job"}
_ACTIVEJOB_ROOTS = {"ApplicationJob", "ActiveJob::Base"}
_PRODUCERS = {"perform_async": "sidekiq", "perform_in": "sidekiq", "perform_at": "sidekiq", "perform_bulk": "sidekiq",
              "perform_later": "activejob"}


def _c(name: Any) -> str:
    return str(name or "").lstrip(":")


def _lexical(scope: str, name: str) -> List[str]:
    """The constants `name` can denote where it is written inside `scope` (`A::B`), innermost first, as Ruby's
    lexical lookup tries them: `A::B::name`, `A::name`, `name`."""
    parts = [p for p in scope.split("::") if p]
    return ["::".join(parts[:i] + [name]) for i in range(len(parts), 0, -1)] + [name]


def _shared_dirs(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a.split("/")[:-1], b.split("/")[:-1]):
        if x != y:
            break
        n += 1
    return n


def ruby_queue_facts(*, parsed_files: Mapping[str, Any]) -> Dict[str, List[Any]]:
    from analyzer_store.call_graph_types import make_symbol_id

    supers: Dict[str, str] = {}
    sidekiq: Dict[str, str] = {}               # class fq -> file
    owner_files: Dict[str, List[str]] = {}     # class fq -> every file that declares it (2026-12-03, review)
    methods: set = set()
    for fid in sorted(parsed_files):
        pf = parsed_files[fid]
        for m in getattr(pf, "methods", None) or ():
            fq = str(getattr(m, "fq_name", "") or "")
            if fq:
                methods.add((fid, fq))
        anc = getattr(pf, "ancestry", None)
        for rec in (anc.get("declarations") or ()) if isinstance(anc, Mapping) else ():
            if not isinstance(rec, Mapping) or not rec.get("owner"):
                continue
            owner = _c(rec["owner"])
            if fid not in owner_files.setdefault(owner, []):
                owner_files[owner].append(fid)
            if rec.get("superclass"):
                supers.setdefault(owner, _c(rec["superclass"]))
            for ev in rec.get("events") or ():
                if isinstance(ev, Mapping) and ev.get("op") == "include" and _c(ev.get("target")) in _SIDEKIQ:
                    sidekiq.setdefault(owner, fid)

    def denotes(scope: str, name: str) -> Optional[str]:
        """The repository class `name` denotes inside `scope`: the first lexical candidate the repository declares.
        2026-12-03 (review): a short-name match took `Services::Importer < Base` for a subclass of the job
        `Jobs::Base`, and `HardWorker` inside `module Admin` for the top-level worker beside `Admin::HardWorker`."""
        for cand in _lexical(scope, name):
            if cand in owner_files:
                return cand
        return None

    activejob: Dict[str, str] = {}
    changed = True
    while changed:   # job classes and their subclasses
        changed = False
        for owner, sup in supers.items():
            if owner in activejob:
                continue
            if sup in _ACTIVEJOB_ROOTS or denotes(owner.rpartition("::")[0], sup) in activejob:
                activejob[owner] = owner_files[owner][0]
                changed = True
    jobs: Dict[str, str] = {**{k: "sidekiq" for k in sidekiq}, **{k: "activejob" for k in activejob if k not in sidekiq}}

    # a job class with `perform` in several files is several applications' own class of that name: each definition is
    # its own consumer (`job:<system>:<class>@<file>`), and a producer reaches the one in its own part of the tree
    performers: Dict[str, List[str]] = {
        owner: [f for f in owner_files[owner] if (f, f"{owner}#perform") in methods] for owner in jobs}

    def job_key(owner: str, fid: str) -> str:
        key = f"job:{jobs[owner]}:{owner}"
        return f"{key}@{fid}" if len(performers[owner]) > 1 else key

    regs: List[Dict[str, Any]] = []
    for owner, system in sorted(jobs.items()):
        for fid in performers[owner]:      # none: an inherited perform is not this class's own consumer
            sym = f"{fid}#{owner}#perform"
            regs.append(ff.make_registration(
                framework=system, language="ruby", kind="SCHEDULED_ENTRY", mechanism="language_convention",
                site={"file": fid, "line": None, "caller_symbol": sym, "registrar": f"{system}.perform"},
                target={"status": ff.EXACT, "symbol": sym, "target_kind": "callable"},
                adapter=ADAPTER, rule=f"{ADAPTER}.ruby.{system}.worker", inputs=list(_INPUTS),
                attributes={"job": {"system": system, "keys": [job_key(owner, fid)], "class": owner}},
                registrar_leaf="perform"))

    sites: List[Dict[str, Any]] = []

    def scan(fid: str, caller: str, scope: str, calls: List[Any]) -> None:
        for c in calls:
            name = str(getattr(c, "method", "") or "")
            if name not in _PRODUCERS or getattr(c, "receiver_kind", None) != "constant":
                continue
            written = str(getattr(c, "receiver", None) or "")
            recv = _c(written)
            if not recv:
                continue
            absolute = written.startswith("::") or bool(getattr(c, "receiver_absolute", False))
            cls = denotes("" if absolute else scope, recv)
            owner = cls if cls in jobs else None
            system = jobs[owner] if owner else _PRODUCERS[name]
            key, status = f"job:{system}:{owner or recv}", ff.EXACT
            if owner and len(performers[owner]) > 1:
                best = max(_shared_dirs(fid, f) for f in performers[owner])
                near = [f for f in performers[owner] if _shared_dirs(fid, f) == best]
                if len(near) == 1:
                    key = job_key(owner, near[0])
                else:
                    status = ff.PARTIAL        # several definitions equally near: which one runs is not stated
            sites.append(xr.make_client_site(
                channel="job", framework=system, language="ruby", file=fid, line=int(getattr(getattr(c, "loc", None), "line", 0) or 0),
                caller=caller, client=f"{recv}.{name}", key=key, key_status=status, raw=recv,
                attributes={"class": owner or recv}, rule=f"{ADAPTER}.ruby.{system}", adapter=ADAPTER,
                inputs=_INPUTS))

    for fid in sorted(parsed_files):
        pf = parsed_files[fid]
        if not getattr(pf, "ok", False):
            continue
        for m in getattr(pf, "methods", None) or ():
            fq = str(getattr(m, "fq_name", "") or "")
            if fq:
                owner_scope = fq.replace(".", "#").split("#", 1)[0]
                scan(fid, f"{fid}#{fq}", owner_scope, list(getattr(m, "calls", None) or ()))
        scan(fid, make_symbol_id(fid, name="<file>"), "", list(getattr(pf, "calls", None) or ()))
    return {"client_sites": sites, "registrations": regs}
