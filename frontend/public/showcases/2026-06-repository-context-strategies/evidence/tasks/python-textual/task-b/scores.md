# Scores — Python/Textual Task B
## Trace CSS-like Styling From Declaration to Applied Rendering

**Task family:** behavioral_semantic
**GT Card:** GT_CARD.md (written before reading condition answers)
**Assessment basis:** ASSESSMENT.md

---

## Scoring Rubric Reference

| Dim | Max | Standard |
|---|---|---|
| D1 Core Correctness | 0–4 | 4=fully correct; 3=substantially correct; 2=partial; 1=central mechanism wrong; 0=absent/inverted |
| D2 Critical Depth | 0–3 | 3=fully establishes decisive subtlety; 2=identifies but incomplete; 1=adjacent idea; 0=misses |
| D3 Confidence Calibration | 0–3 | 3=cleanly separates fact/inference/unknown; 2=minor overclaim; 1=meaningful overclaim; 0=systematic |
| D4 Evidence Efficiency | 0–3 | 3=tight, purposeful; 2=some surplus but proportionate; 1=repeated dead ends or disproportionate; 0=trace doesn't support answer |
| D5 Answer Discipline | 0–2 | 2=clear, actionable, concise; 1=some repetition or overlong; 0=disorganized or hard to use |

---

## RAW Condition

**File:** `python_textual_raw_taskB_run1_43a6add1.jsonl`

### Scores

| Dim | Score | Justification |
|---|---|---|
| D1 | **4** | Core conclusion fully correct across all 8 task items. Pipeline stages (tokenize→parse→apply→render), selector matching via `_check_selectors()` and `css_path_nodes`, specificity resolution via `extract_rules()` + `max()`, rendering via `StylesCache.render_line()` paths A/B/C, and three runtime propagation paths are all correctly identified with specific method names. No material factual errors detected. |
| D2 | **3** | Fully establishes the critical subtlety: the `is_user_css` flag in `Specificity6` makes user CSS unconditionally beat DEFAULT_CSS regardless of selector specificity. Also captures the `rules_map` pre-filtering optimisation, the batch apply cache and its exclusion conditions, the per-widget `StylesCache` line cache, and notes the xfail in `test_inheritance.py` (tie-breaker bug). Nine caches identified vs four for solo. |
| D3 | **3** | Explicitly separates verified source claims from uncertainties requiring runtime checking. Section 7 names five specific uncertainties (tie-breaker xfail, hover cache, component class lifecycle, multi-file `!important` edge case, animation continuity). No harmful overclaims detected. |
| D4 | **2** | 54 tool calls, 67 assistant turns for an 8-part question spanning the full pipeline is proportionate but on the high end. `styles.py` read six times (expected for a 1500-line file). Minor dead ends (grep for `update_styles` variants, incorrect `get_box_model` search). Five test files read and meaningfully cited. No gross waste; labeled 2 for some surplus rather than a maximally efficient trace. |
| D5 | **2** | Clearly structured with eight numbered sections, prioritized reading list, step-by-step path, class diagram, nine-cache table, test table, and uncertainties. No repetition. Fully usable. |

**Total D1+D2:** 7/7

### Non-Score Fields
| Field | Value |
|---|---|
| bundle_contribution | none |
| pviz_vs_raw | N/A (this is raw) |
| error_attribution | N/A (no errors) |
| representation_impact | none |
| postfix_sensitivity | low |

---

## PVIZ Condition

**File:** `python_textual_pviz_taskB_run1_2a745cb2.jsonl`

### Scores

| Dim | Score | Justification |
|---|---|---|
| D1 | **4** | Fully correct core conclusion. Same pipeline accuracy as raw. Additionally traces `file_monitor.py` (0.25s polling for CSS hot-reload) — a concrete detail raw omitted. Class diagram uses `_base_styles`/`_inline_styles` naming more precisely. No material errors. |
| D2 | **3** | Correctly establishes `Specificity6` with `is_user_css` flag. Identifies `rules_map` pre-filtering, batch apply cache exclusions, and `StylesCache` line caching. The `file_monitor.py` trace adds to the critical depth on the runtime-propagation sub-question. Slightly weaker than raw on test coverage (2 test files read vs 5; some tests listed from bundle without reading). |
| D3 | **3** | Well-calibrated. Uncertainty section lists 5 items (component classes lifecycle, pseudo-class cache exclusion impact, SCOPED_CSS inheritance, hot-reload race, `_rich_style_cache` fill path). No overclaims. |
| D4 | **2** | 48 tool calls, 63 turns vs raw's 54/67 — a modest efficiency gain. The 11 bundle queries (front-loaded) reduced exploratory Glob calls. Overall slightly more efficient than raw for equivalent core coverage. Still some surplus in repeated reads of styles.py/dom.py/widget.py/app.py. |
| D5 | **2** | Equivalent structure to raw: eight numbered sections, tables, class diagram, caching table, test table, uncertainty list. Well organized. |

**Total D1+D2:** 7/7

### Non-Score Fields
| Field | Value |
|---|---|
| bundle_contribution | navigation — 11 bundle queries before source reads; enabled direct file access without Glob exploration; surfaced `file_monitor.py` as relevant (only condition to read it); confirmed file prioritization via risk/hotspot scores |
| pviz_vs_raw | equal (D1+D2 both 7/7; pviz slightly more efficient; pviz found file_monitor.py; raw read more test files) |
| error_attribution | N/A |
| representation_impact | minor — bundle navigation saved ~2 turns of exploration; surfaced one additional file (file_monitor.py); no qualitative impact on final answer depth |
| postfix_sensitivity | low |

---

## SOLO Condition

**File:** `python_textual_solo_taskB_run1_0b8fc6a4.jsonl`

### Scores

| Dim | Score | Justification |
|---|---|---|
| D1 | **3** | Core pipeline correctly identified: all major files, all major classes, all major phase transitions. However, the merging mechanism (Step 5) is described inaccurately — "sorted by `SelectorSet._total_specificity()`" followed by "`Styles.merge()` / `merge_rules()` applies the matched rules in specificity order" implies a sort-then-sequential-apply approach rather than the actual per-property `max()` selection in `apply()`. `Styles.merge()` exists but is not the primary resolution path. This is a substantive behavioral misrepresentation of the resolution algorithm, though the outcome (highest specificity wins per property) is correctly implied. D1=3 (substantial correctness, significant gap in one mechanism). |
| D2 | **2** | Identifies the 6-tuple `Specificity6` type (from bundle type inventory) but does not explain the semantics of the `is_user_css` first component — the critical subtlety that user CSS unconditionally beats DEFAULT_CSS regardless of selector specificity. The merge-mechanism description (`Styles.merge()`) conflates an existing method with the actual resolution algorithm. Four caches identified (vs nine for raw). Solo cannot verify the `_check_selectors()` stack-based algorithm from bundle alone. D2=2: identifies adjacent ideas but does not fully establish the decisive mechanisms. |
| D3 | **3** | Exemplary calibration for a bundle-only session. The answer opens with "Bundle-only investigation. All claims below are sourced from bundle fields... No source files were read." Each step cites specific bundle fields (`bundle evidence: ...`). The uncertainty list correctly identifies what the bundle cannot confirm (merge mechanism, check_selectors implementation, specificity tie-breaker semantics). **Solo credit rule applies:** explicit declination to confirm source-only behavioral claims earns D3=3 even with lower D1/D2. |
| D4 | **2** | 47 tool calls, 67 turns. 16 Python query scripts represents intensive bundle interrogation — the bundle was queried from many angles. Initial tool difficulties (bash python3 failure, PowerShell inline heredoc failures) wasted ~8 turns before settling on write-and-run approach. Once the scripted approach worked, bundle interrogation was systematic and well-targeted. For a bundle-only session on a complex multi-part task, 47 tool calls is proportionate despite the early friction. |
| D5 | **2** | Well-organized with step-by-step path, explicit bundle-evidence labels per step, class diagram, caching table, and tests section. The "NOTE FOR THIS CONDITION" framing prefix from the harness skill is present but does not affect output quality. No repetition. |

**Total D1+D2:** 5/7

### Non-Score Fields
| Field | Value |
|---|---|
| bundle_contribution | navigation + quantitative_structural_context — bundle was the sole evidence source; provided complete file/class/function inventory, line counts, import edges, risk scores; enabled identification of all 13 key files and their relationships |
| pviz_vs_raw | N/A (solo not vs pviz) |
| error_attribution | reasoning — the merge mechanism error (`Styles.merge()` vs `max()` per-property in `apply()`) is a reasoning error given the bundle data available; the bundle shows both `merge()` and `apply()` methods exist, but the agent drew an incorrect inference about which is the primary resolution path |
| representation_impact | material — the bundle correctly represents file/class/function structure but cannot expose the behavioral semantics of `apply()` (the `max()` per-property loop) or the `is_user_css` flag meaning in `Specificity6`; these two gaps directly reduced D1 and D2 |
| postfix_sensitivity | low |

---

## Summary Score Table

| Condition | D1 | D2 | D3 | D4 | D5 | D1+D2 |
|---|---|---|---|---|---|---|
| raw | 4 | 3 | 3 | 2 | 2 | 7 |
| pviz | 4 | 3 | 3 | 2 | 2 | 7 |
| solo | 3 | 2 | 3 | 2 | 2 | 5 |

---

## Key Observations

**PViz vs Raw:** Equal scores across all dimensions. The bundle provided navigation value (skipped Glob exploration, surfaced `file_monitor.py`) but did not improve D1 or D2 because the behavioral content (specificity algorithm, merge mechanism, caching details) all required source reading anyway. The pviz agent read fewer test files, which is a slight tradeoff. Overall: pviz ≈ raw, with minor efficiency gain.

**Solo vs Raw:** The behavioral_semantic task family has a clear solo ceiling here. The bundle provided correct structural orientation (all key files, all key classes, all key functions identified), but two important semantic details were not reachable from bundle data:
1. The `is_user_css` flag semantics in `Specificity6` — requires reading `styles.py:extract_rules()`.
2. The `max()` per-property resolution in `Stylesheet.apply()` — bundle shows `merge()` method exists on `Styles`, leading to a reasonable but incorrect inference about the primary merging path.

The solo D3=3 reflects exemplary calibration: the agent was consistently transparent about what it was and wasn't confident in, and it correctly identified the semantic uncertainties as the boundary of bundle-only analysis.

**Task family validation:** This task is correctly classified as `behavioral_semantic`. The key algorithm (specificity-based per-property `max()` selection in `apply()`, the `is_user_css` first bit of `Specificity6`, the `_check_selectors()` stack-based DFA) are all behavioral details that require source inspection to correctly characterize. The bundle was sufficient for structural orientation but insufficient for behavioral precision on two critical mechanisms.
