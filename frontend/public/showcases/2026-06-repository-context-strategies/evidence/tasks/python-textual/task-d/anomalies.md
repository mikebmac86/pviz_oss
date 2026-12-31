# Anomalies — Python / Textual Task D
# Blast Radius and Coupling Analysis for src/textual/app.py

**Date:** 2026-06-23

---

## AD-001 — PT-BR-001 RESOLUTION: Edge Direction Explains 42 vs 679 Discrepancy

**Status:** RESOLVED  
**Prior attribution in CLAUDE.md:** `bundle_representation (query methodology or bundle version)` — INCORRECT  
**Correct attribution:** `reasoning` (solo condition) / `none` (pviz condition)

### Finding

The PViz bundle for python/textual uses a **non-standard edge direction convention**:
- Edges flow FROM the **dependency/library** (src node) TO the **consumer/importer** (dst node)
- This reverses the typical convention where edges flow from importer to imported

Under this convention:
- **"Outgoing from app.py" (679 edges where src=app.py)** = 679 files that **import** app.py (its consumers/dependents)
- **"Incoming to app.py" (42 edges where dst=app.py)** = 42 files that **app.py imports from** (its own dependencies)

The bundle node fields are named to match this convention (though counterintuitively):
- `importers_count=42` = the count of files that **app.py imports** (app.py is the importer of 42 things)
- `dependencies_count=679` = the count of things that **depend on** app.py (679 dependents)

### Evidence

From the pviz session's bundle query (Tool Result 12):
```
Edges where app.py is src (outgoing): 679
  src/textual/app.py -> docs/blog/snippets/.../blocking01.py | import
  [679 doc/test/example files that import app.py]

Edges where app.py is dst (incoming): 42
  src/textual/_log.py -> src/textual/app.py | import
  [42 files that app.py imports from]
```

Cross-verification: `_log.py` appears in app.py's own `imports` list in the node data — confirming that `_log.py → app.py` means "app.py imports _log.py" (i.e., app.py is the dst/consumer, _log.py is the src/dependency).

The pviz condition explicitly noted: "Confirmed edge direction (`src`=dependency, `dst`=dependent): found 679 outgoing edges (679 files depend on app.py), 42 incoming." The solo condition made no such verification.

### How PT-BR-001 Was Generated

The three conditions used different methodologies:
| Condition | Methodology | Result | Interpretation |
|-----------|-------------|--------|----------------|
| raw | `grep "from textual.app import"` across source/tests | ~250 | Correct grep count, limited scope (missed docs/examples with alternate import forms) |
| pviz | Bundle edge query — verified `src=dependency, dst=consumer` | 679 | Correct importer count |
| solo | Bundle node field `importers_count=42` | 42 | Correct field value, wrong semantic interpretation (assumed standard convention where importers_count = files that import this file) |

The CLAUDE.md's annotation that this was "bundle_representation (query methodology or bundle version)" is incorrect. Both conditions queried the same bundle. The discrepancy is explained entirely by:
1. The bundle's non-standard edge direction
2. The solo condition applying the standard convention without verification
3. The raw condition's grep scope limitation (independent of bundle)

### Corrected Attribution
- **Solo condition's 42-importer claim:** `reasoning` — misapplied standard graph convention to a non-standard bundle
- **PViz condition's 679-importer claim:** correct; edge direction was verified
- **Raw condition's 250-importer claim:** `none` (scope limitation, not error; valid grep methodology)
- **PT-BR-001 in CLAUDE.md:** attribution should be updated to `reasoning / scope_limitation`; `bundle_representation` attribution is incorrect

### Impact on Scores

| Condition | Impact |
|-----------|--------|
| pviz | D1=4 (correct count), D3=3 (edge direction explicitly verified), bundle_contribution=quantitative_structural_context |
| solo | D1=2 (blast radius direction inverted), D3=2 (confident overclaim on unchecked assumption), error_attribution=reasoning |
| raw | D1=3 (undercount but valid methodology), D3=2 (no calibration statement about 42 vs 250) |

---

## AD-002 — Solo Condition: Secondary Consequence of Direction Error

**Status:** Noted  
**Type:** `reasoning`

### Finding

The solo condition's direction error has a secondary consequence: the **column values in the "Highest-Impact Dependents" table are also wrong** in their interpretation.

The table lists the 42 files that app.py imports from, ranked by their `importers_count` value (e.g., widget.py: 34, screen.py: 27). The solo interprets `importers_count=34` for widget.py as "34 files that import widget.py" (to gauge cascade propagation risk). But under the correct interpretation, `importers_count=34` means "widget.py imports 34 other files" (widget.py's own outgoing dependency count).

**What was intended:** Rank app.py's dependents by how many things depend on them (to find high-propagation nodes).  
**What was computed:** Listed app.py's dependencies ranked by how many things those files themselves import.

The rankings may still be approximately useful (files that import many things tend to be well-connected) but the metric is wrong.

This is a downstream consequence of AD-001 and is not scored separately.

---

## AD-003 — Raw Condition: Importer Count Discrepancy Not Flagged

**Status:** Noted  
**Type:** `calibration`

### Finding

The raw condition's task prompt contained the metadata line: "42 incoming, 679 outgoing, 721 total edges." The raw condition found ~250 files via grep. The raw condition's final answer does not acknowledge the discrepancy between these two numbers (42 incoming vs 250 grep), nor does it note that 679 outgoing may represent a different direction than what their grep measured.

A well-calibrated answer would have noted: "The task metadata reports 42 incoming edges and 679 outgoing edges; my grep of `from textual.app import` found ~250 files, suggesting either the 42 refers to a different scope, or the edge direction convention differs from standard."

**Impact:** D3 raw = 2 (one meaningful calibration gap).  
This is a calibration issue only — the raw condition's core analysis is sound and the 250 figure is a valid empirical finding.

---

## AD-004 — Postfix Sensitivity: Task is Acutely Sensitive to Edge Direction Convention

**Status:** Informational  
**Type:** `benchmark_design`

### Finding

Task D is unusual in that the most common structural metric (importer count) flips by 16× depending on which edge direction convention is assumed. This makes it an exceptionally sensitive test of whether bundle-using conditions verify edge direction before reporting structural metrics.

- A condition that verifies direction correctly: 679 importers (pviz)
- A condition that assumes standard convention: 42 "importers" (solo)
- A condition using grep (no bundle): ~250 (scope-limited but independent)

**Postfix sensitivity:** high  
**Benchmark design implication:** For structural tasks where edge direction is ambiguous from field names alone, the benchmark should either:
(a) Use a bundle with standard edge direction, OR
(b) Include an orientation query in the task or skill preamble confirming the convention, OR
(c) Expect and score for edge direction verification as a D3 component

This task inadvertently tests a meta-skill (bundle edge direction verification) that was not part of the stated task requirements. The pviz condition was rewarded for it; the solo penalized.

---

## Non-Anomalies (Confirmed)

The following were investigated and found to NOT require anomaly registration:

1. **SCC size discrepancy (solo: 66, pviz: 66 conceptual / 41 runtime):** Both conditions are using the same bundle. The pviz additionally found a `scc_id_runtime` field showing 41 modules in the runtime SCC. The solo only queried `scc_size` (conceptual, 66). No discrepancy — different fields accessed.

2. **pviz temp script cleanup:** The pviz condition deleted count_symbols.py, count_app_attrs.py, count_app_attrs2.py at the end of the session. This is appropriate housekeeping, not an anomaly.

3. **pviz "importers_count" field inconsistency:** The pviz answer uses the `importers_count=42` value correctly (labeling it "App's own direct imports: 42") even though the field name is misleading. The final answer is correct. No anomaly.
