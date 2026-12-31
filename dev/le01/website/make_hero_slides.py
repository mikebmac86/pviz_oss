# SPDX-License-Identifier: AGPL-3.0-only
"""Compute the home page slideshow from real analyses.

usage: python make_hero_slides.py <runs dir with <demo id>/bundle.json> <frontend dir>

Writes frontend/lib/heroSlides.generated.ts. Every number and every drawn shape comes from a demo's bundle (or, for the
call-resolution bar, from lib/demoData.generated.ts, which the demo pipeline already built from the same bundles), so
the slideshow stays true when the demo set rotates. Change SLIDE_SOURCES to feature other demos.

Six slides, each from the demo that shows its idea best (December 2026 set):
  cycle       Flask       the largest import cycle: a ring of its files and links, the other files as faint dots, the most-linked named
  resolution  Prometheus  where every call site went (repository, library, ambiguous, unresolved, dynamic)
  treemap     Tokio       where the lines of code live, by folder, source against test files, every folder named in a list
  hubs        Fastify     the files the most others import
  blast       Gson        how far a change travels: every file as a bar sorted by reach, one named file marked
  routes      Lobsters    the route map: a row per controller, a dot per route coloured by verb, one route followed through
"""
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

SLIDE_SOURCES = {
    "cycle": "flask",
    "resolution": "prometheus",
    "treemap": "tokio",
    "hubs": "fastify",
    "blast": "gson",
    "routes": "lobsters",
}
BLAST_FILE = "JsonElement.java"  # a widely used file of the Gson demo, found by name


def load_bundle(runs: Path, demo_id: str) -> dict:
    with open(runs / demo_id / "bundle.json", encoding="utf-8") as f:
        return json.load(f)


def nodes_of(b: dict) -> list[dict]:
    n = b["nodes"]
    return list(n.values()) if isinstance(n, dict) else list(n)


def structural_edges(b: dict, ids: set[str]):
    for e in b["edges"]:
        if e.get("structural") is False:
            continue
        s, d = e["src"], e["dst"]
        if s in ids and d in ids and s != d:
            yield s, d


def demos_data(fe: Path) -> dict[str, dict]:
    s = (fe / "lib/demoData.generated.ts").read_text(encoding="utf-8")
    start = s.index("export const DEMOS: Demo[] = ") + len("export const DEMOS: Demo[] = ")
    data = json.loads(s[start : s.rindex("];") + 1])
    return {d["id"]: d for d in data}


def short(path: str, keep: int = 2) -> str:
    parts = path.split("/")
    return "/".join(parts[-keep:])


# ---------------------------------------------------------------------------------------------------- cycle
def cycle_slide(b: dict, demo: dict) -> dict:
    ns = nodes_of(b)
    size = Counter(n["scc_id"] for n in ns if n.get("scc_size", 1) > 1)
    scc, count = size.most_common(1)[0]
    members = sorted((n for n in ns if n.get("scc_id") == scc), key=lambda n: n["file"])
    ids = {n["node_id"] for n in members}
    index = {n["node_id"]: i for i, n in enumerate(members)}
    edges = sorted({(index[s], index[d]) for s, d in structural_edges(b, ids)})
    degree = Counter()
    for s, d in edges:
        degree[s] += 1
        degree[d] += 1
    k = len(members)
    out_nodes = []
    for i, n in enumerate(members):
        a = -math.pi / 2 + 2 * math.pi * i / k
        out_nodes.append({"label": short(n["file"]), "x": round(0.5 + 0.42 * math.cos(a), 4), "y": round(0.5 + 0.42 * math.sin(a), 4),
                          "degree": degree[i]})
    # the six most-linked files, most first: they are numbered on the ring and named in the list beside it
    ranked = sorted(range(k), key=lambda i: (-degree[i], i))[:6]
    repo = demo["provenance"]["repository"]
    return {
        "kind": "cycle", "demoId": demo["id"], "repo": repo,
        "title": f"{repo}: {count} of {len(ns)} files are tangled in one import cycle",
        "caption": f"Every file in the loop can reach every other through imports ({len(edges)} imports tie them together). The faint dots are the other files of the repository.",
        "data": {"files": count, "total": len(ns), "links": len(edges), "nodes": out_nodes, "edges": [list(e) for e in edges],
                 "labelled": ranked, "others": len(ns) - count},
    }


# ---------------------------------------------------------------------------------------------------- resolution
def resolution_slide(demo: dict) -> dict:
    h = demo["headline"]
    cb = h["callBreakdown"]
    repo = demo["provenance"]["repository"]
    parts = [("resolved", "In this repository", cb["resolved"]), ("external", "Libraries", cb["external"]),
             ("ambiguous", "Ambiguous", cb["ambiguous"]), ("unresolved", "Unresolved", cb["unresolved"]),
             ("dynamic", "Chosen at run time", cb["dynamic"])]
    total = h["callSites"]
    inrepo = cb["resolved"] + cb["ambiguous"] + cb["unresolved"]  # what the percentage is a percentage of
    assert round(100 * cb["resolved"] / inrepo) == h["inRepoPct"], (cb, h["inRepoPct"])
    assert abs(sum(p[2] for p in parts) + cb.get("macro", 0) - total) <= 1, (sum(p[2] for p in parts), total)
    return {
        "kind": "resolution", "demoId": demo["id"], "repo": repo,
        "title": f"{repo}: {h['inRepoPct']}% of in-repo calls resolved",
        "caption": f"Of {total:,} call sites in production code, {inrepo:,} could reach the repository's own code. Library and run-time calls are left out of the percentage, not guessed.",
        "data": {"total": total, "inRepoPct": h["inRepoPct"], "scope": h.get("callScope", "production"),
                 "parts": [{"id": i, "label": l, "count": c} for i, l, c in parts]},
    }


# ---------------------------------------------------------------------------------------------------- treemap
def squarify(sizes: list[float], x: float, y: float, w: float, h: float) -> list[tuple[float, float, float, float]]:
    total = sum(sizes)
    areas = [s * w * h / total for s in sizes]
    rects: list[tuple[float, float, float, float]] = []

    def worst(row: list[float], side: float) -> float:
        s = sum(row)
        return max(max(side * side * r / (s * s), (s * s) / (side * side * r)) for r in row)

    i = 0
    while i < len(areas):
        side = min(w, h)
        row = [areas[i]]
        j = i + 1
        while j < len(areas) and worst(row + [areas[j]], side) <= worst(row, side):
            row.append(areas[j])
            j += 1
        s = sum(row)
        if w >= h:  # lay the row as a column on the left
            cw = s / h
            cy = y
            for a in row:
                rects.append((x, cy, cw, a / cw))
                cy += a / cw
            x += cw
            w -= cw
        else:
            rh = s / w
            cx = x
            for a in row:
                rects.append((cx, y, a / rh, rh))
                cx += a / rh
            y += rh
            h -= rh
        i = j
    return rects


TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "benches", "benchmarks", "bench", "e2e", "testdata", "testing"}
TEST_FILE = re.compile(r"(^test_|^Test[A-Z]|[a-z0-9]Tests?\.\w+$|_test\.|\.test\.|\.spec\.|_spec\.)")


def is_test_path(path: str) -> bool:
    """Test code, found by folder and file names (the bundle does not flag files): a folder named tests/spec/benches,
    or a file named test_x.py, XTest.java, x_test.go, x.test.ts, x_spec.rb. An approximation, and the slide says so."""
    parts = path.split("/")
    return any(p.lower() in TEST_DIRS for p in parts[:-1]) or bool(TEST_FILE.search(parts[-1]))


def treemap_slide(b: dict, demo: dict) -> dict:
    ns = nodes_of(b)
    groups: Counter = Counter()
    test_lines: Counter = Counter()
    for n in ns:
        parts = n["file"].split("/")
        key = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) > 1 else "(root)")
        groups[key] += n.get("sloc") or 0
        if is_test_path(n["file"]):
            test_lines[key] += n.get("sloc") or 0
    drawn = sum(groups.values())      # the lines of the files drawn, for the shares of the cells
    # The number stated is the demo page's own headline (the bundle's loc.total_sloc). The sum over every file node can
    # run a little higher (Lobsters: 22,854 against 22,790: a few file types the headline leaves out), and two totals
    # for one analysis is exactly what must not happen; only percentages are drawn on the cells, so they agree.
    total = demo["headline"]["sloc"]
    ranked = groups.most_common()
    top = ranked[:9]
    rest = sum(v for _, v in ranked[9:])
    rest_tests = sum(test_lines[k] for k, _ in ranked[9:])
    if rest:
        top.append(("other", rest))
    rects = squarify([v for _, v in top], 0, 0, 100, 60)
    tests_pct = round(100 * sum(test_lines.values()) / drawn) if drawn else 0

    def kind(lab: str, v: int) -> str:   # a folder is "tests" when most of its lines are in test files
        t = rest_tests if lab == "other" else test_lines[lab]
        return "tests" if v and t * 2 > v else "src"

    repo = demo["provenance"]["repository"]
    if tests_pct >= 1:
        title = f"{repo}: {total:,} lines of code, {tests_pct}% of them in test files"
    else:
        title = f"{repo}: where the {total:,} lines of code live"
    return {
        "kind": "treemap", "demoId": demo["id"], "repo": repo,
        "title": title,
        "caption": f"{len(ns)} files, drawn by folder; area is lines of code. Test files are found by folder and file names, so the share is approximate.",
        "data": {"sloc": total, "files": len(ns), "width": 100, "height": 60, "testsPct": tests_pct,
                 "cells": [{"label": lab, "sloc": v, "pct": round(100 * v / drawn, 1), "kind": kind(lab, v), "x": round(r[0], 3), "y": round(r[1], 3),
                            "w": round(r[2], 3), "h": round(r[3], 3)} for (lab, v), r in zip(top, rects)]},
    }


# ---------------------------------------------------------------------------------------------------- hubs / blast
def importer_maps(b: dict):
    ns = nodes_of(b)
    ids = {n["node_id"] for n in ns}
    inn = defaultdict(set)
    for s, d in structural_edges(b, ids):
        inn[d].add(s)
    return ns, {n["node_id"]: n for n in ns}, inn


def hubs_slide(b: dict, demo: dict) -> dict:
    ns, by, inn = importer_maps(b)
    top = sorted(inn.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:6]
    repo = demo["provenance"]["repository"]
    first_file, first_n = by[top[0][0]]["file"], len(top[0][1])
    return {
        "kind": "hubs", "demoId": demo["id"], "repo": repo,
        "title": f"{first_file} is imported by {first_n} files in {repo}",
        "caption": f"The most depended-on files, of {len(ns)}. A change to the first one reaches the most code.",
        "data": {"total": len(ns), "items": [{"file": by[k]["file"], "importers": len(v)} for k, v in top]},
    }


def blast_slide(b: dict, demo: dict) -> dict:
    ns, by, inn = importer_maps(b)
    start = next(k for k in by if by[k]["file"].endswith("/" + BLAST_FILE) or by[k]["file"] == BLAST_FILE)
    reach: dict[str, int] = {}     # for every file: how many files a change to it can reach (the files that depend on it)
    for k in by:
        seen, stack = {k}, [k]
        while stack:
            x = stack.pop()
            for y in inn[x]:
                if y not in seen:
                    seen.add(y)
                    stack.append(y)
        reach[k] = len(seen) - 1
    total = len(ns)
    order = sorted(reach, key=lambda k: (-reach[k], by[k]["file"]))
    sizes = [reach[k] for k in order]
    direct = len(inn[start])
    transitive = reach[start]
    most = sum(1 for r in sizes if r * 2 >= total)   # files that can reach at least half of the repository
    none = sum(1 for r in sizes if r == 0)           # files nothing depends on
    repo = demo["provenance"]["repository"]
    return {
        "kind": "blast", "demoId": demo["id"], "repo": repo,
        "title": f"{repo}: a change to {BLAST_FILE} can reach {transitive} of {total} files",
        "caption": f"{direct} files import {BLAST_FILE} directly; the rest reach it through other files. Each bar is one file: how many files a change to it can reach.",
        "data": {"file": by[start]["file"], "name": BLAST_FILE, "direct": direct, "transitive": transitive, "total": total,
                 "reach": sizes, "rank": order.index(start), "mostCount": most, "noneCount": none},
    }


# ---------------------------------------------------------------------------------------------------- routes
def routes_slide(b: dict, demo: dict) -> dict:
    inv = b["framework"]["inventories"]
    # only routes whose path the analyzer resolved exactly: a slide is no place for "{?}/mails/:id"
    routes = sorted((r for r in inv["routes"] if r.get("method") and r.get("path") and r.get("target")
                     and r.get("path_status") == "EXACT" and "{?}" not in r["path"]),
                    key=lambda r: (r["method"], r["path"]))
    total = inv["routes_total"]
    by_controller: dict[str, list[dict]] = defaultdict(list)
    for r in routes:
        by_controller[r["target"].partition("#")[2].split("#")[0]].append(r)
    ranked = sorted(by_controller.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    verbs = Counter(r["method"] for r in routes)
    # one route followed from its path to the handler and its file: a PATCH when there is one (the less usual verb)
    example = next((r for r in routes if r["method"] == "PATCH"), routes[len(routes) // 2])
    file, _, sym = example["target"].partition("#")
    repo = demo["provenance"]["repository"]
    mapped = len(routes)
    return {
        "kind": "routes", "demoId": demo["id"], "repo": repo,
        "title": f"{repo}: {mapped} of {total} routes traced to their controller actions",
        "caption": "From the framework's own route declarations to the action that serves each one. The rest are left out because their path or handler cannot be fixed from the source.",
        "data": {"total": total, "mapped": mapped,
                 "verbs": {"GET": verbs["GET"], "POST": verbs["POST"], "other": mapped - verbs["GET"] - verbs["POST"]},
                 "controllers": [{"name": name.replace("Controller", ""), "verbs": [r["method"] for r in lst]} for name, lst in ranked[:8]],
                 "moreControllers": max(0, len(ranked) - 8),
                 "example": {"method": example["method"], "path": example["path"], "handler": sym, "file": file}},
    }


def main():
    runs, fe = Path(sys.argv[1]), Path(sys.argv[2])
    demos = demos_data(fe)

    def d(kind):
        return demos[SLIDE_SOURCES[kind]]

    slides = [
        cycle_slide(load_bundle(runs, SLIDE_SOURCES["cycle"]), d("cycle")),
        resolution_slide(d("resolution")),
        treemap_slide(load_bundle(runs, SLIDE_SOURCES["treemap"]), d("treemap")),
        hubs_slide(load_bundle(runs, SLIDE_SOURCES["hubs"]), d("hubs")),
        blast_slide(load_bundle(runs, SLIDE_SOURCES["blast"]), d("blast")),
        routes_slide(load_bundle(runs, SLIDE_SOURCES["routes"]), d("routes")),
    ]
    out = fe / "lib/heroSlides.generated.ts"
    body = json.dumps(slides, indent=2, ensure_ascii=False)
    out.write_text(
        "// lib/heroSlides.generated.ts\n"
        "// GENERATED by dev/le01/website/make_hero_slides.py from the demo analyses. Do not edit by hand:\n"
        "// every number and every drawn shape below comes from a bundle.\n"
        'import type { HeroSlide } from "./heroSlideTypes";\n\n'
        f"export const HERO_SLIDES: HeroSlide[] = {body};\n",
        encoding="utf-8", newline="\n")
    print("wrote", out, out.stat().st_size, "bytes;", [s["kind"] for s in slides])


if __name__ == "__main__":
    main()
