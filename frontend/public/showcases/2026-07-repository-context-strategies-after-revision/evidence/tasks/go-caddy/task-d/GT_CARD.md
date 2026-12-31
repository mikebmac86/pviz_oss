## GT Card: Go/Caddy Task D

**Task prompt (verbatim or condensed):** Blast radius and coupling analysis for `github.com/caddyserver/caddy/v2`. Identify direct and transitive dependents, most load-bearing symbols, cycles, structural risk indicators, and test coverage for highest-risk areas. Produce a source-grounded report with 7 required sections.

**Task family:** mixed

**Core mechanism / structural conclusion:**
`github.com/caddyserver/caddy/v2` is Caddy's foundational "god package" — it defines the module registry, core lifecycle interfaces, Config struct, Context, admin API, Replacer, logging, and network listeners in a single import unit. It has 37 direct package-level importers (highest in the repo), 4 outgoing dependencies (all internal), no compile-time or runtime cycles (scc_size=1), a risk score of 206.9 (bundle top rank), and LOC=10,348 / SLOC=7,046 with 21.8% comment density. A breaking change to its top symbols propagates to 80+ files.

**Critical depth point:**
The decisive subtlety is identifying **which specific symbols are most load-bearing and why**, and recognizing the gap between bundle-visible structural ranking (exported symbol list) and source-verified usage frequency (grep counts). The complete answer requires either (a) source reads + grep to measure how many files reference each symbol, or (b) honest acknowledgment that without call-edge data, ranking is structural inference only. The other critical depth point is **context.go's `LoadModule`**: it is the most architecturally central symbol (referenced in 104 files per grep), yet it has only `Example` functions in its test file — no `Test` functions — making it the highest-risk uncovered area for a refactor.

**Required conclusions:**
- 37 direct package importers; 42 total transitive (37 + 5 transitive-only packages)
- No cycles: scc_size=1, scc_size_runtime=1, cycle_nodes=0
- Most load-bearing symbols: `caddy.Module` interface + `caddy.ModuleInfo` + `caddy.RegisterModule` form the mandatory triple (every module's `init()` + `CaddyModule()`); `caddy.Context` / `LoadModule` is most broadly referenced by file count (104 files)
- Structural risk indicators: 10,348 LOC, 37 importers, risk_score=206.9 (top in repo); package covers 8+ distinct concern areas — single import unit for all
- Test coverage: 7 in-package test files cover admin API, NetworkAddress parsing, Replacer, module registry ID, concurrent config access, listeners, logging filter; critical gap at `context.go` (LoadModule: only Example functions, no Test functions) and `caddy.go` lifecycle (tested indirectly via admin_test or integration only)
- Integration test surface in `caddytest/integration` (test-only importer, 4,862 LOC) provides broad end-to-end coverage but is not in-package

**Disallowed claims:**
- That cycles exist (they do not — scc_size=1 for target)
- That bundle provides call-frequency edges (it does not — only `go:import:internal` edges at 0.8 confidence)
- That specific symbol reference counts are known from bundle alone without source reads
- That `context_test.go` has no tests at all — it has Examples (just no Test functions)
- That the blast radius is only 37 packages (transitive adds 5 more, and external plugins are unbounded)

**Acceptable evidence by condition:**
- raw: N/A (no raw condition for this task)
- pviz: Bundle for topology/metrics/cycles/risk-score/export list; source reads + grep for symbol reference counts and test coverage depth; evidence mode = source_plus_bundle
- solo: Bundle only for all claims; structural ranking of exports is acceptable; must hedge that call-frequency is unknown; cycle and importer counts are directly available; evidence mode = bundle_only

**Known representation limits:**
- Bundle has only `go:import:internal` edges — no call edges, no symbol-resolution edges. True invocation frequency per symbol is not in the bundle.
- Bundle treats the entire `github.com/caddyserver/caddy/v2` package as a single node; per-file granularity of which symbol lives where is not directly exposed.
- `test_to_source_ratio=0.021` in bundle summary reflects node-level test node count, not actual coverage percentage.
- Bundle's SCC analysis uses `scc_scope: production_only` — test-only import paths not modeled in SCC.

**Expected solo ceiling:**
Solo can correctly establish: importer count (37), outgoing dep count (4), scc_size=1 (no cycles), LOC/SLOC, risk score, export/interface list from language_facts, broad test function inventory from node's function list, and transitive dependent set via BFS on edges. Solo cannot establish: per-symbol reference counts across the repo, whether specific test functions have meaningful coverage (vs. shallow), which source files contain which symbols.

**Source authority:**
- `source/caddy.go` — Config struct, lifecycle (Run/Load/provisionContext)
- `source/modules.go` — Module interface, ModuleInfo, RegisterModule, GetModule/GetModules
- `source/context.go` — Context struct, LoadModule (most widely referenced method)
- `source/admin.go` / `admin_test.go` — admin API and its coverage
- `source/context_test.go` — confirms LoadModule coverage is Example-only (no Test functions)
- `caddy_bundle_standard.json` — edges, node metrics, SCC, summary.change_risk, summary.cycles
