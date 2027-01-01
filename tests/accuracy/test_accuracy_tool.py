# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests of tests/accuracy/accuracy.py (standard library + pytest; no engine, no Docker).

    python -m pytest tests/accuracy -q -p no:cacheprovider
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import accuracy  # noqa: E402


def _edge(i, lang="python", sites=1):
    return {"language": lang, "caller_file": f"a{i}.py", "caller_symbol": f"a{i}.py#f", "callee_file": "b.py",
            "callee_symbol": f"b.py#g{i}", "confidence": 0.9, "reason": "r", "call_site_count": sites,
            "sample_lines": [i + 1], "container_key": None}


def _row(i, lang="python", reason="x"):
    return {"language": lang, "caller_file": f"a{i}.py", "caller_symbol": f"a{i}.py#f", "callee_name": f"h{i}",
            "line": i + 1, "receiver": None, "reason": reason}


def _bundle(n_edges=6, lang="python"):
    return {"meta": {"pviz_engine": "e1"},
            "call_graph": {"edges": [_edge(i, lang, sites=1 + i % 3) for i in range(n_edges)],
                           "summary": {"by_language": {lang: {"call_sites_total": 99}}, "truncated": False}}}


def _diag(n=5, lang="python"):
    return {"schema": "pviz.call_graph_diagnostics_population.v1",
            "rows": {"EXTERNAL": [_row(i, lang) for i in range(n)],
                     "AMBIGUOUS": [],
                     "UNRESOLVED": [_row(100 + i, lang) for i in range(n)]}}


def _sample(tmp_path, bundle, diag, per=3, name="s.jsonl"):
    b = tmp_path / "bundle.json"
    b.write_text(json.dumps(bundle), encoding="utf-8")
    (tmp_path / "bundle.call_diagnostics.json").write_text(json.dumps(diag), encoding="utf-8")
    out = tmp_path / name
    assert accuracy.main(["sample", str(b), "--per-stratum", str(per), "--repo", "r", "--commit", "c", "-o", str(out)]) == 0
    return out


def _label(path, fn):
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        obj = json.loads(line)
        if "_meta" not in obj:
            fn(obj)
        lines.append(json.dumps(obj, sort_keys=True))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_sample_is_stratified_and_reproducible(tmp_path):
    a = _sample(tmp_path, _bundle(), _diag(), name="a.jsonl")
    edges = _bundle()
    edges["call_graph"]["edges"].reverse()                       # population order must not matter
    b = _sample(tmp_path, edges, _diag(), name="b.jsonl")
    # the rows are identical (the meta line differs only by the hash of the reordered bundle file)
    assert a.read_text(encoding="utf-8").splitlines()[1:] == b.read_text(encoding="utf-8").splitlines()[1:]
    meta, rows = accuracy.read_sheet(a)
    assert meta["strata"] == accuracy.read_sheet(b)[0]["strata"]
    assert meta["strata"]["python"]["RESOLVED_INTERNAL"] == {"units": 6, "call_sites": 12, "sampled": 3}
    assert meta["strata"]["python"]["UNRESOLVED"] == {"units": 5, "call_sites": 5, "sampled": 3}
    assert "AMBIGUOUS" not in meta["strata"]["python"]           # empty stratum
    assert sorted({r["status"] for r in rows}) == ["EXTERNAL", "RESOLVED_INTERNAL", "UNRESOLVED"]
    assert all(r["verdict"] == "" and r["labeller"] == "" for r in rows)


def test_a_unit_keeps_its_place_when_the_population_grows(tmp_path):
    small = {r["id"] for r in accuracy.read_sheet(_sample(tmp_path, _bundle(6), _diag(), per=100, name="s.jsonl"))[1]}
    big = {r["id"] for r in accuracy.read_sheet(_sample(tmp_path, _bundle(9), _diag(), per=100, name="g.jsonl"))[1]}
    assert small <= big


def test_score_precision_external_and_recall(tmp_path):
    sheet = _sample(tmp_path, _bundle(4), _diag(4), per=4)

    def label(o):
        o["labeller"] = "t"
        if o["status"] == "RESOLVED_INTERNAL":
            wrong = o["engine_target"] == "b.py#g0"
            o["verdict"], o["truth"] = ("wrong_internal", "c.py#g0") if wrong else ("correct", "")
        elif o["status"] == "EXTERNAL":
            internal = o["callee_name"] == "h0"
            o["verdict"], o["truth"] = ("internal", "c.py#h0") if internal else ("correct", "")
        else:
            o["verdict"] = "dynamic"
    _label(sheet, label)
    meta, rows = accuracy.read_sheet(sheet)
    r = accuracy.score_language("python", rows, meta["strata"]["python"])
    assert r["labelled"] == {"RESOLVED_INTERNAL": 4, "EXTERNAL": 4, "AMBIGUOUS": 0, "UNRESOLVED": 4, "DYNAMIC": 0}
    assert r["precision_resolved"] == 0.75 and r["external_correct"] == 0.75
    assert r["unresolved_internal_share"] == 0.0
    # edges have 1, 2, 3, 1 call sites (i % 3 + 1); edge 0 (1 site) is wrong: 6 of 7 sites correct
    assert r["precision_resolved_site_weighted"] == pytest.approx(6 / 7)
    # found 6 sites; missed: 1 wrongly resolved site + 1 of 4 EXTERNAL sites that is internal
    assert r["recall_estimate"] == pytest.approx(6 / (6 + 1 + 1))
    lo, hi = r["precision_ci95"]
    assert lo < 0.75 < hi
    assert r["wrong_edges"] == [("a0.py#f", "b.py#g0", "c.py#g0")]


def test_unlabelled_and_unknowable_rows_do_not_count(tmp_path):
    sheet = _sample(tmp_path, _bundle(4), _diag(4), per=4)
    first = {"done": False}

    def label(o):
        if o["status"] == "RESOLVED_INTERNAL" and not first["done"]:
            o.update(verdict="unknowable", labeller="t")
            first["done"] = True
    _label(sheet, label)
    meta, rows = accuracy.read_sheet(sheet)
    r = accuracy.score_language("python", rows, meta["strata"]["python"])
    assert r["labelled"]["RESOLVED_INTERNAL"] == 0 and r["unknowable"] == 1
    assert r["precision_resolved"] is None and r["recall_estimate"] is None


@pytest.mark.parametrize("change,message", [
    (dict(verdict="internal", labeller="t"), "not valid for status RESOLVED_INTERNAL"),
    (dict(verdict="correct", labeller=""), "needs a labeller"),
    (dict(verdict="wrong_internal", labeller="t", truth=""), "needs the true target"),
])
def test_invalid_labels_are_refused(tmp_path, change, message):
    sheet = _sample(tmp_path, _bundle(2), _diag(0), per=2)
    seen = {"n": 0}

    def label(o):
        if o["status"] == "RESOLVED_INTERNAL" and seen["n"] == 0:
            o.update(change)
            seen["n"] = 1
    _label(sheet, label)
    with pytest.raises(SystemExit) as e:
        accuracy.read_sheet(sheet)
    assert message in str(e.value)


def test_merge_carries_a_label_only_while_the_engine_answer_is_unchanged(tmp_path):
    old = _sample(tmp_path, _bundle(3), _diag(0), per=3, name="old.jsonl")
    _label(old, lambda o: o.update(verdict="correct", labeller="t"))
    changed = _bundle(3)
    # same call (same identity) is no longer the same answer only if the identity changes; change one target:
    changed["call_graph"]["edges"][0]["callee_symbol"] = "z.py#other"
    new = _sample(tmp_path, changed, _diag(0), per=3, name="new.jsonl")
    out = tmp_path / "merged.jsonl"
    assert accuracy.main(["merge", str(old), str(new), "-o", str(out)]) == 0
    _, rows = accuracy.read_sheet(out)
    labelled = [r for r in rows if r["verdict"]]
    assert len(labelled) == 2 and all(r["engine_target"] != "z.py#other" for r in labelled)


def test_wilson_interval():
    assert accuracy.wilson(0, 0) == (None, None)
    lo, hi = accuracy.wilson(50, 50)
    assert 0.92 < lo < 0.94 and hi == 1.0


def test_label_writes_a_labellers_file_into_the_sheet_and_validates_it(tmp_path):
    sheet = _sample(tmp_path, _bundle(2), _diag(0), per=2)
    _, rows = accuracy.read_sheet(sheet)
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({rows[0]["id"]: {"verdict": "correct", "truth": "", "note": "import on line 3"},
                                  "not-in-sheet": {"verdict": "correct"}}), encoding="utf-8")
    assert accuracy.main(["label", str(sheet), str(labels), "--labeller", "t"]) == 0
    _, after = accuracy.read_sheet(sheet)
    done = [r for r in after if r["verdict"]]
    assert len(done) == 1 and done[0]["labeller"] == "t" and done[0]["note"] == "import on line 3"
    labels.write_text(json.dumps({rows[1]["id"]: {"verdict": "wrong_internal", "truth": ""}}), encoding="utf-8")
    with pytest.raises(SystemExit):
        accuracy.main(["label", str(sheet), str(labels), "--labeller", "t"])


def test_identical_call_sites_on_one_line_are_one_unit(tmp_path):
    diag = _diag(0)
    diag["rows"]["UNRESOLVED"] = [_row(1), _row(1), _row(1), _row(2)]
    sheet = _sample(tmp_path, _bundle(0), diag, per=10)
    meta, rows = accuracy.read_sheet(sheet)
    assert len({r["id"] for r in rows}) == len(rows) == 2
    assert sorted(r["call_sites"] for r in rows) == [1, 3]
    assert meta["strata"]["python"]["UNRESOLVED"] == {"units": 2, "call_sites": 4, "sampled": 2}
