# Assessment — Python/Textual Task B
## Trace CSS-like Styling From Declaration to Applied Rendering

**Task family:** behavioral_semantic
**Conditions assessed:** raw, pviz, solo
**GT Card written:** before reading condition answers. Source grounded in `src/textual/css/` and adjacent files.

---

## Condition: RAW

### Session Metrics
- **Assistant turns:** 67
- **Tool calls:** 54
- **Source files read:** 14 unique (tokenize.py, parse.py, model.py, stylesheet.py, match.py, styles.py ×6 passes, _styles_builder.py, _style_properties.py, dom.py ×multiple, box_model.py, widget.py, _styles_cache.py, app.py)
- **Test files read:** 5 (test_stylesheet.py, test_programmatic_style_changes.py, test_inheritance.py, test_css_reloading.py, test_parse.py)
- **Subagent delegation:** None
- **Dead ends:** Minor — searched for `get_box_model` as a module-level function (it is `Widget._get_box_model`); several grep pattern misses on `update_styles` before finding the right variants. No lost branches of consequence.

### Evidence Footprint
Systematic, thorough, and target-appropriate. The agent read all core files in the CSS module (`css/tokenize.py`, `css/parse.py`, `css/model.py`, `css/match.py`, `css/stylesheet.py`, `css/styles.py`, `css/_styles_builder.py`, `css/_style_properties.py`) plus the two key integration files (`dom.py`, `app.py`) and the rendering infrastructure (`widget.py`, `_styles_cache.py`, `box_model.py`). The multiple passes on `styles.py` are expected for a 1500+ line file where different sections were needed for different sub-questions.

The five test files were read directly; their content meaningfully supported the answer (the xfail in `test_inheritance.py` is cited; the programmatic style change tests inform the runtime section).

High tool-call count (54) is proportionate to the task's eight sub-questions spanning the full pipeline.

### Final Answer Quality

**Summary (task item 1):** Correct and concise five-phase framing: tokenize → parse → resolve → apply → render. The agent named the exact method at each phase transition.

**Reading list (task item 2):** Accurate and well-prioritized; 10 files listed in defensible priority order. `_styles_builder.py` appropriately ranked 3rd (where to add a new property). `_style_properties.py` correctly identified as descriptor layer.

**Implementation path (task item 3):** Detailed and source-grounded at each step:
- **Parsing:** Correctly traces `Stylesheet._parse_rules()` → `parse()` → `tokenize()` → `substitute_references()` → `RuleSet` production via `StylesBuilder.add_declaration()`. Variable token substitution correctly described.
- **Selector matching:** Correctly identifies `rules_map` pre-filtering (intersection of `rules_map.keys()` with `node._selector_names`) before the full `_check_selectors()` check. The stack-based DFA in `match.py` is described correctly.
- **Specificity resolution:** Correctly describes `extract_rules()` yielding a 6-tuple `Specificity6 = (is_user_css, is_important, id_score, class_score, type_score, tie_breaker)` and `max()` per-property selection. The `is_user_css` bit (flag=1 for user CSS, 0 for DEFAULT_CSS) making user rules always beat default rules regardless of other specificity is explicitly stated.
- **Apply cache:** Correctly describes the batch cache keyed on `(parent, id, classes, pseudo_classes_key, css_type_name)` and its exclusion conditions for structural pseudo-classes.
- **Rendering:** `StylesCache.render_line()` paths A/B/C (border-row, padding-row, content-row) correctly described with source backing.
- **Runtime propagation:** Three paths correctly traced: class/pseudo-class changes → `update_node_styles()` → `stylesheet.update_nodes()`; inline style changes → descriptor `__set__` → `refresh()`; hot-reload → `css_monitor` → `reparse()` + `update()`.

**Key relationships (task item 4):** Class diagram accurate. Named `_css_styles` for the node's base styles object (vs `_base_styles` in the GT card) — this is a naming nuance (both refer to the same underlying Styles object; `_base_styles` is the attribute name on `RenderStyles`, while `_css_styles` is the field on `DOMNode` that `RenderStyles._base_styles` points to). Not a factual error.

**Caching (task item 5):** Excellent. Identifies nine distinct caches: `_parse_cache` LRU(64), `_style_parse_cache` LRU(4096), the per-`update_nodes` batch cache, `StylesCache._cache` per widget, `_box_model_cache`, `_rich_style_cache`, the gutter cache, `_css_bases` lru_cache, and `parse_selectors` lru_cache. Most other conditions miss several of these.

**Tests (task item 6):** Correctly identifies `tests/css/` directory and five specific test files with accurate descriptions. Notes the xfail in `test_inheritance.py` for the tie-breaker bug — a detail only visible from reading the test file.

**Uncertainties (task item 7):** Well-calibrated. Identifies: tie-breaker precedence (xfail), hover pseudo-class in apply cache behavior, component class lifecycle, `!important` in multi-file user CSS edge cases, animation continuity. These are genuine uncertainties not confirmable from source alone.

### Explicit Uncertainty Statements
- "The actual precedence when `Widget2.DEFAULT_CSS` uses the same selector as `Widget1.DEFAULT_CSS` is not clearly resolved in source alone; runtime verification needed."
- "`test_inheritance.py` marks the priority test `xfail`"
- "Whether `:hover` is in that exclusion list needs verification"
- "Whether this is re-run on every `apply()` or only on style changes is source-verifiable but requires tracing through `_component_styles` lifecycle at runtime."
- "Whether a new `apply()` during an in-flight animation interrupts, restarts, or is ignored needs runtime observation."

---

## Condition: PVIZ

### Session Metrics
- **Assistant turns:** 63
- **Tool calls:** 48 (11 bundle queries + 37 source/search)
- **Source files read:** 13 unique — same core set as raw, plus `file_monitor.py`; missing `box_model.py`, `_style_properties.py`, `tokenizer.py` (read via tokenize.py in raw)
- **Test files read:** 2 (test_stylesheet.py, test_programmatic_style_changes.py) — fewer than raw's 5
- **Subagent delegation:** None
- **Dead ends:** None identified

### Bundle Queries
11 Python `json` scripts executed against `textual_bundle_standard.json`:
1. Top-level schema inspection (keys)
2. Nodes with paths matching CSS/style/tcss/stylesheet/selector
3. Classes in CSS module
4. Functions in CSS module
5. Import edges from/to CSS module files
6. `apply()` function detail from stylesheet node
7. `_check_selectors()` detail from match node
8. `RenderStyles` class detail
9. Risk/hotspot scores for CSS files
10. Node detail for `stylesheet.py`
11. `_styles_cache.py` node detail

### Bundle Contribution
**Classification: navigation**

The bundle enabled the agent to skip exploratory Glob calls (raw used 2 Glob passes to find source files; pviz went directly to CSS files). The bundle also surfaced `file_monitor.py` as relevant — the hot-reload CSS file monitor — which raw did not read. The 11 bundle queries were concentrated in the opening phase and successfully oriented the agent to the correct files before any source reads.

The bundle's risk/hotspot scores and import edges confirmed that `stylesheet.py`, `styles.py`, and `_styles_builder.py` are the highest-traffic files, reinforcing correct prioritization.

However, the bundle did not add information beyond navigation: the specificity algorithm, `initial` handling, and cache semantics all required source reading to confirm. The agent read fewer test files (2 vs 5) — the bundle does not contain test assertions.

Concrete evidence of contribution: pviz agent is the only condition to identify and read `file_monitor.py` (the CSS hot-reload polling mechanism), a specific detail the bundle's import-edge data surfaced.

### Evidence Footprint
Slightly more efficient than raw (48 vs 54 tool calls, 63 vs 67 turns) with equivalent source coverage for the core pipeline files. The tradeoff: fewer test files read. The bundle front-loading (11 queries) took ~8 turns; thereafter the agent proceeded similarly to raw.

### Final Answer Quality
The pviz final answer covers all 8 task items at equivalent depth to raw. Key observations:

- Correctly identifies the 6-tuple `Specificity6 = (is_user_css, is_important, id_score, class_score, type_score, tie_breaker)`.
- Correctly uses `_base_styles` / `_inline_styles` terminology in the class diagram (more precise than raw's `_css_styles`).
- Correctly identifies the four-layer caching structure (parse cache, apply cache, style-parse cache, render-line cache) plus the rich/visual style caches cleared by `notify_style_update()`.
- Identifies `file_monitor.py` and its 0.25s polling cycle — additional concrete detail vs raw.
- Lists more tests than the 2 it actually read (`test_css_reloading.py`, `test_nested_css.py`, `test_styles_cache.py`, etc.) in the tests section — some of these were inferred from the bundle's node list rather than read. The two actually-read test files are accurately described.
- Uncertainty section appropriately identifies component class lifecycle, structural pseudo-class exclusion from cache, SCOPED_CSS inheritance behavior, hot-reload race conditions.

No material factual errors detected. Quality is equivalent to raw.

---

## Condition: SOLO

### Session Metrics
- **Assistant turns:** 67
- **Tool calls:** 47 (9 inline bundle queries + 16 write/run Python query scripts + 1 cleanup + 1 Glob + 1 Bash ls)
- **Source files read:** 0 (bundle only, as required by condition)
- **Bundle queries total:** ~25 (inline attempts + 16 scripted queries)
- **Initial difficulties:** Bash `python3` failed; PowerShell inline heredoc failed; pivoted to writing `.py` files (query1.py through query16.py), which worked

### Bundle Queries (16 Named Scripts)
The agent wrote and executed 16 Python scripts against the bundle:
1. Schema inspection (top-level keys, metadata)
2. Module/file enumeration (all nodes with paths)
3. CSS module node detail (`css/` subdirectory nodes)
4. Class inventory for CSS module files
5. Function inventory for `stylesheet.py`
6. Function inventory for `match.py` and `model.py`
7. Function inventory for `styles.py`
8. Function inventory for `_styles_builder.py`
9. Import edges FROM CSS module files
10. Import edges TO CSS module files
11. `DOMNode` class detail (from dom.py node)
12. Widget class detail (render-related functions)
13. `App` class functions (stylesheet-related)
14. `StylesCache` class detail (_styles_cache.py)
15. Risk/complexity scores for CSS-related files
16. `_style_properties.py` and `scalar.py` function inventories

### Bundle Contribution to Solo
The bundle provided: the complete file and class inventory, function signatures, line counts, import relationships, and risk scores for all CSS module files. This allowed the agent to correctly identify the full pipeline structure, all 13 key files, and the major classes and functions at each stage.

### Final Answer Quality

**Summary (task item 1):** Accurate 7-step framing. Correctly covers all major stages including `StylesCache`, runtime updates, and `notify_style_update()`. The bundle was sufficient to identify the main actors.

**Reading list (task item 2):** Accurate and well-ordered. Correctly lists 13 files with accurate size information (from bundle). Includes `_resolve.py` and `scalar.py` which raw and pviz mentioned only briefly — showing the bundle's completeness for structural enumeration.

**Implementation path (task item 3):**
- Steps 1–4 (intake, tokenization, parsing, StylesBuilder dispatch): Correct at the level the bundle can support — correct file names, correct class names, correct function names. Method bodies not confirmed.
- **Step 5 (matching + merging): Important discrepancy.** The solo agent says: "Matched rules are gathered and sorted by `SelectorSet._total_specificity()` (6-tuple: `Specificity6` type from `css/types.py`). `Styles.merge()` / `merge_rules()` applies the matched rules in specificity order onto the node's `RenderStyles.base`." This describes a sort-then-sequential-apply approach. The actual mechanism is: collect all (specificity, value) pairs per property key → pick the single maximum per key (`max()` in `apply()`). `Styles.merge()` exists as a method (the bundle sees it) but it is not the primary merging mechanism in `apply()`. This is a meaningful behavioral misrepresentation — the difference matters for understanding how ties are handled and how `initial` values interact with specificity.
- Step 6 (RenderStyles): Correctly identifies `base` + `inline` composition with inline winning.
- Step 7 (layout): Correctly identifies `_resolve.py`, `scalar.py`, `box_model.py`.

**Specificity6 treatment:** The solo agent correctly identifies that a 6-tuple `Specificity6` type exists in `css/types.py`, but does not explain the semantics of each component. The critical `is_user_css` flag (which makes user CSS unconditionally beat DEFAULT_CSS regardless of selector specificity) is not surfaced — the bundle shows the type exists but not its field semantics.

**Key relationships (task item 4):** Accurate at structural level. The class diagram correctly shows `RenderStyles` with `.base` (Styles) and `.inline` (Styles). However, `RenderStyles.get_rule()` checking inline first is asserted without source confirmation.

**Caching (task item 5):** Partially correct. Lists `_parse_cache`, `_style_parse_cache`, the apply batch cache, `StylesCache._cache`. Missing: `_box_model_cache`, `_rich_style_cache`, `_css_bases` lru_cache, `parse_selectors` lru_cache. The four listed caches are correct.

**Tests (task item 6):** Lists `tests/css/` files from bundle node inventory. Cannot describe test content since no files were read, but correctly identifies the relevant test directory.

**Uncertainties (task item 7):** Well-calibrated. The solo agent is appropriately explicit: "All claims below are sourced from bundle fields... No source files were read." Correctly identifies that step 5 (merge mechanism), the specificity tie-breaker semantics, and the `_check_selectors()` implementation details would require source confirmation.

### Explicit Uncertainty Statements
- "Bundle-only investigation. All claims below are sourced from bundle fields (nodes, classes_detailed, functions_detailed, imports, edges). No source files were read. Confidence labels follow each claim group."
- Each step is labeled with "Bundle evidence:" citing the specific bundle fields used.
- The agent appropriately notes what the bundle can and cannot confirm.

---

## Cross-Condition Comparison

| Dimension | Raw | PViz | Solo |
|---|---|---|---|
| Core pipeline identified | ✅ complete | ✅ complete | ✅ complete |
| Parsing mechanism | ✅ tokenizer FSM, substitute_references | ✅ same | ⚠️ correct names, body unverified |
| Selector matching algorithm | ✅ stack-based DFA, css_path_nodes | ✅ same | ⚠️ function identified, body unverified |
| Merge mechanism | ✅ max() per property, extract_rules() | ✅ same | ❌ described as Styles.merge() / sort-then-apply |
| Specificity6 is_user_css flag | ✅ explicit | ✅ explicit | ❌ not explained |
| Runtime propagation | ✅ 3 paths traced | ✅ 3 paths + file_monitor | ✅ identified via App.refresh_css / notify_style_update |
| Caching coverage | ✅ 9 caches | ✅ 5 caches | ⚠️ 4 caches |
| Tests | ✅ 5 read + described | ✅ 2 read, more listed from bundle | ⚠️ listed from bundle, not read |
| file_monitor.py | ❌ not read | ✅ read (bundle-guided) | ⚠️ not read, hot-reload attributed to App |
| xfail tie-breaker noted | ✅ | ❌ | ❌ |
