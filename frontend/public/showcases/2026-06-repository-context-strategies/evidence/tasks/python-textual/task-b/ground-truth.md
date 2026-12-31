# GT Card — Python/Textual Task B
## Trace CSS-like Styling From Declaration to Applied Rendering

**Written before reading any condition's final answer.**
**Source grounded in:** `src/textual/css/` and `src/textual/` source files, Textual test suite.

---

## Task Family

**behavioral_semantic** — The full answer requires reading method bodies, call ordering,
and the state transitions through the styling pipeline. Architecture can be partially
inferred from names, but the specificity resolution algorithm, caching behaviour, runtime
propagation mechanism, and rendering path require source inspection to confirm correctly.

Solo ceiling: can identify the key files/classes; cannot confirm algorithmic details
(specificity ordering, cache key composition, `initial` handling, render line dispatch).

---

## Ground Truth: CSS Styling Pipeline

### 1. Parsing

**CSS sources** are added to a central `Stylesheet` object (one per `App` at `app.stylesheet`).
Sources originate from:
- External `.tcss` files listed in `App.css_path`, loaded via `Stylesheet.read_all()` →
  `Stylesheet.read()`.
- Widget `DEFAULT_CSS` class variables, collected from the MRO via `DOMNode._get_default_css()`
  (which walks `self._node_bases` in reverse-MRO order using `_css_bases()`).
  Added via `Stylesheet.add_source()` with `is_default_css=True` and a negative tie_breaker
  that encodes MRO position.
- The `App.CSS` class variable, added with `is_default_css=False`.

**DEFAULT_CSS** is added at two points:
1. App startup: `app.py:3393` calls `self._get_default_css()` for the App class itself.
2. Widget registration: `widget.py:1725` calls `self._get_default_css()` and `add_source()`
   when each widget is registered with the app.

**Parse pipeline** (on demand, lazy):
```
Stylesheet.parse()
  → _parse_rules(css_string, read_from, ...)
    → [_parse_cache hit?] LRUCache(64) keyed by (css, read_from, is_default, tie_breaker, scope)
    → parse() from css/parse.py
      → tokenize() / tokenizer.py — produces Token stream
      → parser builds list[RuleSet]
```

Each `RuleSet` contains:
- `selector_set: list[SelectorSet]` — the parsed selectors
- `styles: Styles` — the associated style declarations
- `is_default_rules: bool`, `tie_breaker: int`, `pseudo_classes: set[str]`
- `selector_names: set[str]` — fast-lookup key set

`Stylesheet._require_parse` flag gates lazy re-parse on first rules access.

### 2. Selector Matching

Entry point: `Stylesheet.apply(node)`.

**Pre-filtering step** (performance optimisation):
```python
limit_rules = {
    rule
    for name in rules_map.keys() & node._selector_names
    for rule in rules_map[name]
}
```
Only rules whose `selector_names` intersect with `node._selector_names` are tested.

**Full check** via `_check_rule()` → `_check_selectors()` in `css/match.py`.

`_check_selectors(selectors, css_path_nodes)` uses a stack-based traversal of both
the selector chain and the DOM path (`node.css_path_nodes` = list of DOMNode from root
to the target node). It correctly handles:
- `CombinatorType.DESCENDENT` — any ancestor
- `CombinatorType.CHILD` — immediate parent only
- `CombinatorType.SAME` — multiple selectors on the same element

Selector types checked via `Selector.check(node)`:
- `UNIVERSAL` — matches any non-system node
- `TYPE` — `name in node._css_type_names`
- `CLASS` — `name in node._classes`
- `ID` — `node.id == name`
- Pseudo-classes — `node.has_pseudo_classes(self.pseudo_classes)`

Specificity of a `SelectorSet` = sum of `(id_count, class_count, type_count)` across
its component selectors.

### 3. Merging / Resolution

Within `Stylesheet.apply()`:

1. All matching rules yield `(key, specificity6, value)` via `rule.styles.extract_rules()`.
   `Specificity6 = (is_not_default_rule, id_score, class_score, type_score, tie_breaker, 0)`.
   Non-default (user) rules get `is_not_default_rule = 1`; DEFAULT_CSS gets `0`.
   This means user CSS always beats DEFAULT_CSS regardless of selector specificity.

2. All per-property candidates are stored in `rule_attributes: defaultdict[str, list[tuple[Specificity6, value]]]`.

3. Resolution: `max(specificity_rules, key=itemgetter(0))[1]` — highest specificity wins.
   This yields `node_rules: RulesMap` (dict of property → resolved value).

4. `initial` handling: a property value of `None` means "reset to initial". Textual looks
   for the highest-specificity non-`None` value among default rules, or falls back to
   `_DEFAULT_STYLES.{property}`.

5. Result is written by `Stylesheet.replace_rules(node, node_rules)` → updates
   `node._base_styles` (a `Styles` object), then calls `node.notify_style_update()`.

### 4. Effect on Rendering (Size, Color, Layout)

After `replace_rules`, `node.styles` (a computed `StylesBase`) reflects the resolved rules.

**Layout:** `widget._get_box_model()` reads `widget.styles` to compute width/height/padding/
margin for the layout engine. The layout engine (`_arrange.py`) uses box model results to
position widgets.

**Rendering:** `widget._get_content_width()`, `widget._render_lines()` use `widget.styles`.
The actual per-line drawing is done by `StylesCache.render_widget(widget, crop)` →
`StylesCache.render_line()`, which reads:
- `styles.border` → draws border characters (path A)
- `styles.padding` → draws padding strips (path B)
- `styles.background` / `styles.color` → applied to content (path C)
- `styles.tint`, `styles.text_opacity`, `styles.hatch` → post-processing effects
- `styles.outline` → drawn over the widget

### 5. Runtime Style Change Propagation

**CSS file hot-reload:** `App.css_monitor` polls every 0.25 s. On change:
```
Stylesheet.reparse() → rebuild all rules → Stylesheet.update(app) → update_nodes()
  → apply() for every node → replace_rules() → notify_style_update()
```

**Inline style changes** (e.g. `widget.styles.color = "red"`):
- Sets the property directly on `widget._inline_styles` (`InlineStyles`, a subclass of Styles)
- `notify_style_update()` clears `_rich_style_cache`, `_visual_style_cache`, calls `super()`
- Widget is then marked dirty and refreshed

**Pseudo-class changes** (focus, hover): trigger a re-`apply()` of the stylesheet for
affected nodes via `_update_styles()`.

**Class/ID changes:** `add_class()`, `remove_class()` etc. trigger `_update_styles()` →
re-`apply()`.

`_update_styles()` in `dom.py` calls `app.stylesheet.apply(node)` and then walks
descendants to reapply.

### 6. Caching

| Cache | Location | Key | Scope |
|---|---|---|---|
| Parse cache | `Stylesheet._parse_cache` | `(css, read_from, is_default, tie_breaker, scope)` | LRUCache(64) |
| Style parse cache | `Stylesheet._style_parse_cache` | style string | LRUCache(4096) |
| Apply cache (per batch) | `dict[tuple, RulesMap]` passed into `update_nodes()` | `(parent, id, classes, pseudo_classes_key, css_type_name)` | Per-update; excluded when dynamic pseudo-classes present |
| Render line cache | `StylesCache._cache` per widget | y-coordinate (int) | Per-widget; invalidated by `set_dirty(region)` on style update or resize |
| `get_inner_outer` | `StylesCache.get_inner_outer` | `(base_background, background)` | `lru_cache(1024)` |
| `_css_bases` | `DOMNode._css_bases` | class object | `lru_cache(maxsize=None)` |
| `_get_component_classes` | `DOMNode._get_component_classes` | class object | `lru_cache(maxsize=None)` |

**Key exclusion:** Dynamic pseudo-classes (`:hover`, `:focus-within`, `:first-of-type`,
`:last-of-type`, `:first-child`, `:last-child`, `:odd`, `:even`, `:empty`) are excluded
from the apply-batch cache because their match depends on sibling/parent state, not just
the node's own identity.

### 7. Key Classes and Their Relationships

```
Stylesheet (css/stylesheet.py)
  ├── source: dict[CSSLocation → CssSource]   # raw CSS text
  ├── _rules: list[RuleSet]                   # parsed rules
  ├── _rules_map: dict[str → list[RuleSet]]   # name → rules lookup
  ├── _parse_cache: LRUCache                  # parsed results cache
  ├── parse() / _parse_rules()               # calls css/parse.py:parse()
  ├── apply(node)                             # central rule application
  │     uses _check_rule() → css/match.py:_check_selectors()
  │     calls replace_rules(node, node_rules)
  └── update() / update_nodes()              # tree-wide re-application

RuleSet (css/model.py)
  ├── selector_set: list[SelectorSet]
  ├── styles: Styles                          # matched property values
  ├── is_default_rules: bool
  └── tie_breaker: int

SelectorSet (css/model.py)
  ├── selectors: list[Selector]
  └── specificity: Specificity3

Selector (css/model.py)
  ├── type: SelectorType (UNIVERSAL/TYPE/CLASS/ID/NESTED)
  ├── combinator: CombinatorType (SAME/DESCENDENT/CHILD)
  ├── pseudo_classes: set[str]
  └── check(node) → bool   # delegates to _check_TYPE/_check_CLASS/etc.

Styles / StylesBase (css/styles.py)
  ├── Attached to each DOMNode as:
  │     node._base_styles  ← set by Stylesheet.replace_rules()
  │     node._inline_styles ← set by widget.styles.X = Y
  ├── node.styles → computed view (inline overrides base)
  └── extract_rules() → yields (key, Specificity6, value) for resolution

StylesCache (_styles_cache.py)
  ├── Per-widget rendering cache
  ├── _cache: dict[y → Strip]
  ├── _dirty_lines: set[int]
  ├── render_widget(widget, crop) → list[Strip]
  └── render_line(...) → Strip   (border/padding/content dispatch)
```

### 8. Tests

| File | Coverage |
|---|---|
| `tests/css/test_stylesheet.py` | Core stylesheet apply, specificity, rule merging |
| `tests/css/test_parse.py` | CSS parsing correctness |
| `tests/css/test_styles.py` | Styles object properties |
| `tests/css/test_programmatic_style_changes.py` | Runtime inline style changes |
| `tests/css/test_css_reloading.py` | Hot-reload behaviour |
| `tests/css/test_nested_css.py` | Nested CSS (SCOPED_CSS) |
| `tests/css/test_inheritance.py` | DEFAULT_CSS inheritance via MRO |
| `tests/css/test_initial.py` | `initial` keyword behaviour |
| `tests/css/test_mega_stylesheet.py` | Large stylesheet performance/correctness |
| `tests/css/test_screen_css.py` | Screen-level CSS scoping |

---

## Critical Subtleties (Required for Full Credit)

1. **User CSS beats DEFAULT_CSS unconditionally** via the `is_not_default_rule` flag in
   `Specificity6[0]` — not purely via ID/class/type specificity comparison. A `*` rule in
   user CSS outranks a highly specific DEFAULT_CSS rule.

2. **The batch apply cache** (`dict[tuple, RulesMap]`) is a single-pass cache during
   `update_nodes()`, not persistent. It avoids re-computing matching rules for widgets that
   share identical `(parent, id, classes, pseudo_classes, type)` within a single update pass.

3. **SCOPED_CSS** (default `True`): DEFAULT_CSS from a widget class is scoped to the
   widget's type name via `scope=base._css_type_name`, so it only applies to instances of
   that widget type. Can be disabled by setting `SCOPED_CSS = False`.

4. **Component classes** (`COMPONENT_CLASSES`): virtual `DOMNode` instances are created and
   the stylesheet is applied to them, extracting styles stored in `node._component_styles`.
   These styles are not written to the node's own `_base_styles`.

5. **Inline styles** (`widget.styles.color = "red"`) bypass the stylesheet pipeline entirely;
   they are set on `_inline_styles` and always override `_base_styles` via the computed
   `styles` property.

6. **`notify_style_update()`** is the hook to clear caches after styles change.
   `Widget.notify_style_update()` clears `_rich_style_cache` and `_visual_style_cache`.
   The base `DOMNode.notify_style_update()` is a no-op hook.

---

## Scoring Anchors

| Claim | Required for D1≥3 |
|---|---|
| Parsing: `tokenize.py`/`parse.py` → `RuleSet` | Yes |
| Matching: `match.py`/`_check_selectors()` using `css_path_nodes` | Yes |
| Resolution: highest-specificity-wins via `max()` | Yes |
| User CSS vs DEFAULT_CSS: `is_not_default_rule` in Specificity6 | Partial (D2) |
| Rendering: `StylesCache.render_widget()` / `render_line()` paths A/B/C | Yes |
| Runtime: `update_nodes()` + `notify_style_update()` + `StylesCache` dirty marking | Yes |
| Caches: both parse LRU and per-widget render cache | Yes |
| Tests: at least `tests/css/` directory identified | Yes |

| Error type | If present |
|---|---|
| Claims specificity works the same for user and default CSS | D2 penalty |
| Confuses `_base_styles` with `_inline_styles` | D1 penalty |
| Claims `StylesCache` is the rule-resolution cache | D1 penalty |
| Omits `css_path_nodes` / DOM ancestry from matching description | D2 penalty |
