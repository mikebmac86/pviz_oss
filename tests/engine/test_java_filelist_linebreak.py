# SPDX-License-Identifier: AGPL-3.0-only
"""A file name with a line break must not add paths to the Java helper's file list (2026-12 security review: the extra
lines were paths of the attacker's choosing for the JVM to open). Such a file is left out; the rest is parsed."""
from __future__ import annotations

from pathlib import Path

from analyzer.java.java_parse import javaparser_engine as eng


def test_paths_with_line_breaks_are_left_out_of_the_list(tmp_path):
    good = tmp_path / "A.java"
    good.write_text("class A {}\n")
    evil_lf = tmp_path / ("x\n/proc/self/environ\nz.java")
    evil_cr = tmp_path / ("y\r/etc/passwd\rz.java")
    list_path, skipped = eng._write_file_list([good, Path(str(evil_lf)), Path(str(evil_cr))])
    try:
        lines = list_path.read_text(encoding="utf-8").splitlines()
        assert lines == [str(good.resolve())]                       # exactly one path, and it is the real one
        assert len(skipped) == 2
        assert not any("/proc/self/environ" in ln or "/etc/passwd" in ln for ln in lines)
    finally:
        list_path.unlink()


def test_a_list_of_only_unsafe_names_writes_nothing():
    list_path, skipped = eng._write_file_list([Path("a\nb.java")])
    assert list_path is None and len(skipped) == 1


def test_normal_paths_are_listed_in_order(tmp_path):
    files = []
    for name in ("B.java", "A.java"):
        f = tmp_path / name
        f.write_text("class X {}\n")
        files.append(f)
    list_path, skipped = eng._write_file_list(files)
    try:
        assert skipped == []
        assert list_path.read_text(encoding="utf-8").splitlines() == [str(f.resolve()) for f in files]
    finally:
        list_path.unlink()
