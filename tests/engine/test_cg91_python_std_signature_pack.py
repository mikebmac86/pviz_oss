# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul phase 1 (L2 + L4), measured on pallets/click: the image carries a signature pack of Python's
standard library (typeshed's stdlib stubs, pinned by version and hash; analyzer/python_std_pack.py), and a call on a
receiver whose type a std source PROVES is the standard library's: `logging.getLogger(..)`, `io.StringIO()`,
`Path(..).read_text().splitlines()`, a `for` / comprehension target over a typed value, `with open(..) as f`, a std
annotation. Before, `log.setLevel(..)` on a local variable was AMBIGUOUS (`python_receiver_shadowed_by_local_binding`)
because the repository also declares a method of that name; a chain's receiver had no type at all.

NOT std's: an instance of a repository class (its method resolves internally), a name a repository module defines
(`from helper import Path`), `super()` (the repository's parent class).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

PY = {
    "app/__init__.py": "",
    "app/helper.py": (
        "class Path:\n    def read_text(self):\n        return ''\n\n"
        "class Repo:\n    def setLevel(self, n):\n        pass\n    def getvalue(self):\n        return 1\n"
        "    def splitlines(self):\n        return []\n    def startswith(self, s):\n        return True\n"
        "    def strip(self):\n        return ''\n    def lower(self):\n        return ''\n"
        "    def read(self):\n        return ''\n    def write(self, x):\n        pass\n"
    ),
    "app/main.py": (
        "import io\nimport logging\nimport os\nfrom pathlib import Path\n\nfrom app.helper import Repo\nfrom app import helper\n\n\n"
        "class Base(Repo):\n    def __init__(self):\n        super().__init__()  # N-super\n\n\n"
        "def go(p: Path, name: str):\n"
        "    log = logging.getLogger('x')\n"
        "    log.setLevel(10)  # S-logger\n"
        "    buf = io.StringIO()\n"
        "    buf.getvalue()  # S-stringio\n"
        "    lines = p.read_text().splitlines()  # S-chain\n"
        "    for line in lines:\n"
        "        line.startswith('#')  # S-loop\n"
        "    out = [c.lower() for c in name]  # S-comp\n"
        "    os.getcwd().strip()  # S-ospath\n"
        "    with open('f') as fh:\n"
        "        fh.read()  # S-open\n"
        "    return out\n\n\n"
        "def not_std():\n"
        "    r = Repo()\n"
        "    r.write(1)  # N-repo-instance\n"
        "    q = helper.Path()\n"
        "    q.read_text()  # N-repo-path\n"
    ),
}

_ROWS: list = []


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "py-std-pack"
    for rel, text in PY.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg91-python-std-pack")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    rows += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    _ROWS.extend(rows)
    lines = PY["app/main.py"].splitlines()

    def _find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == "app/main.py" and r.get("line") == line
                and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
        assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
        return hits[0]
    return _find


@pytest.mark.parametrize("marker,callee", [
    ("S-logger", "setLevel"), ("S-stringio", "getvalue"), ("S-chain", "splitlines"), ("S-chain", "read_text"),
    ("S-loop", "startswith"), ("S-comp", "lower"), ("S-ospath", "strip"), ("S-open", "read"),
])
def test_a_call_on_a_std_typed_receiver_is_std(find, marker, callee):
    row = find(marker, callee)
    assert row["status"] == "EXTERNAL" and row["reason"] == "python_std_method_call", row


def test_an_instance_of_a_repository_class_is_not_std(find):
    row = find("N-repo-instance", "write")
    assert row["status"] == "RESOLVED_INTERNAL" and row["callee_symbol"].endswith("Repo.write"), row


@pytest.mark.parametrize("marker,callee", [("N-repo-path", "read_text"), ("N-super", "__init__")])
def test_a_repository_name_or_super_is_not_called_std(find, marker, callee):
    assert find(marker, callee)["reason"] != "python_std_method_call"


def test_the_image_carries_the_python_std_pack():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.python_std_pack import load_pack
    pack = load_pack()
    assert pack is not None, "the Python std signature pack is missing from the image"
    assert pack.method("builtins.str", "startswith") == ("builtins.str", "builtins.bool")
    assert pack.method("pathlib.Path", "read_text")[1] == "builtins.str"
    assert pack.iter_item(["builtins.list", ["builtins.str"]]) == "builtins.str"
