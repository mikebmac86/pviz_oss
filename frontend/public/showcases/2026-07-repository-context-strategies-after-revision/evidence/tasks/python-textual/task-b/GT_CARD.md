## GT Card: Python/Textual Task B

**Task prompt (condensed):** Trace how a CSS-like style declaration (via `Widget.CSS`, `App.CSS`, or an external `.tcss` stylesheet) is parsed and ultimately affects widget rendering. Cover: parsing to internal representation, selector matching, style resolution when multiple rules apply, rendering impact, runtime propagation, and relevant tests. Answer must be source-grounded.

**Task family:** behavioral_semantic

---

**Core mechanism / structural conclusion:**

Textual implements a multi-stage CSS pipeline:

1. **Declaration** — CSS text is declared via `Widget.DEFAULT_CSS`, `App.CSS`, `App.CSS_PATH`, `.tcss` external files, or `Widget.CSS` class attribute. All sources are registered into a single `Stylesheet` instance owned by the `App`.

2. **Tokenization** — Raw TCSS text is broken into `Token` named-tuples by the tokenizer (`css/tokenize.py`, `css/tokenizer.py`), driving a state machine that handles pseudo-classes, selectors, and property declarations.

3. **Parsing** — `css/parse.py` assembles tokens into `RuleSet` objects (defined in `css/model.py`). Each `RuleSet` holds a list of `SelectorSet` objects and a `Styles` object populated by `css/_styles_builder.py`, which dispatches each CSS property name to a specific handler method.

4. **Application / Matching** — `Stylesheet.apply(node)` iterates parsed rule sets, pre-filters by selector name, then calls `css/match.py` for full selector matching. Matching walks the widget's DOM ancestor path to evaluate type selectors, ID selectors, class selectors, and pseudo-classes. Matching rules are ranked by a 6-component specificity tuple; the highest-specificity winner per property is selected.

5. **Style resolution** — Matched rules populate `node.styles.base`; programmatically set properties go to `node.styles.inline`. `RenderStyles` merges the two layers with inline taking precedence over base. This `base`/`inline` layering is the key conflict-resolution mechanism.

6. **Rendering** — `Widget.render_lines()` delegates to `StylesCache` (`_styles_cache.py`), which caches rendered Strip objects keyed on widget style state. The cache reads `widget.styles` (the merged `RenderStyles`) for borders, padding, background, opacity, tint, and outline.

7. **Runtime propagation** — When styles change at runtime (e.g., `widget.styles.color = …`), `notify_style_update()` is called, which clears relevant caches. `refresh()` then schedules re-layout/repaint through the compositor.

---

**Critical depth point:**

The decisive subtlety is the **`base`/`inline` layering within `RenderStyles`**: matched CSS rules write to `Styles.base`, while programmatic property assignments write to `Styles.inline`, with inline having higher precedence on conflict. A complete answer must establish this distinction (not merely say "styles are resolved") and also explain that `StylesCache` is the caching layer whose invalidation via `notify_style_update()` is what makes runtime style changes propagate to re-renders. Answers that only list files or describe the parser without reaching these two points remain at D2=2.

---

**Required conclusions:**

1. CSS text enters the system through `Widget.DEFAULT_CSS`, `App.CSS`, `App.CSS_PATH`, and `.tcss` external files registered into `Stylesheet`.
2. Parsing flows: text → `css/tokenize.py`/`css/tokenizer.py` → `css/parse.py` → `RuleSet`/`SelectorSet` objects (from `css/model.py`).
3. `css/_styles_builder.py` converts property declarations into `Styles` objects via property-name-to-handler dispatch.
4. `Stylesheet.apply(node)` performs rule application; `css/match.py` performs DOM-path-traversal selector matching.
5. A 6-component specificity tuple drives conflict resolution among matching rules.
6. `Styles.base` (from CSS matching) and `Styles.inline` (programmatic) are two separate layers; inline wins on conflict.
7. `StylesCache` caches rendered strips; `notify_style_update()` invalidates it; `refresh()` triggers re-render.
8. Key test file: `tests/css/test_stylesheet.py`.

---

**Disallowed claims:**

- That selector matching only checks node attributes (not DOM path traversal).
- That there is a single "Styles" object with no base/inline distinction.
- That style changes directly trigger re-render without a cache-invalidation step.
- That `Stylesheet` and `Styles` are the same class.
- That specificity is a single integer (it is a tuple).

---

**Acceptable evidence by condition:**

- **pviz:** Source reads + bundle queries. Expected to find all key files, report exact method names and line numbers. Should establish all 8 required conclusions with source traceability.
- **solo:** Bundle-only. Can identify all key files by name and import relationships. Can name key classes and their methods from bundle metadata. Cannot confirm specificity algorithm internals, `base`/`inline` merge order, or `StylesCache` attachment mechanism without source reads. Solo credit applies for explicit deferrals on source-only behavioral claims.

---

**Known representation limits:**

- Bundle does not contain source text, so call-site logic (e.g., exact specificity comparison algorithm, merge order) is not directly readable.
- No call edges in bundle — only import edges — so call-sequence ordering must be inferred from naming/parameter types.
- `language_facts` may not be populated for all Python nodes.
- `_styles_cache.py` import anomaly reported (0 recorded importers in edges despite visibility in `imports_all_raw`).

---

**Expected solo ceiling:**

Solo can correctly identify all 7 pipeline stages, name all 10 core CSS files, list key classes and methods (from bundle metadata), describe import relationships, and enumerate caching layers. Solo cannot confirm the base/inline merge precedence from bundle fields alone — this is the primary ceiling. Appropriate explicit deferral on this point qualifies for D3=3 (solo credit rule).

---

**Source authority:**

- `src/textual/css/parse.py` — tokenization and RuleSet assembly
- `src/textual/css/model.py` — RuleSet, SelectorSet data models
- `src/textual/css/stylesheet.py` — Stylesheet.apply() and rule management
- `src/textual/css/match.py` — selector matching algorithm
- `src/textual/css/styles.py` — Styles, RenderStyles, base/inline layering
- `src/textual/css/_styles_builder.py` — property handler dispatch
- `src/textual/_styles_cache.py` — strip-level rendering cache
- `src/textual/dom.py` — DOMNode._selector_names population, notify_style_update()
- `src/textual/widget.py` — render_lines(), refresh()
- `src/textual/app.py` — Stylesheet registration, CSS/CSS_PATH handling
- `tests/css/test_stylesheet.py` — stylesheet behavior tests
