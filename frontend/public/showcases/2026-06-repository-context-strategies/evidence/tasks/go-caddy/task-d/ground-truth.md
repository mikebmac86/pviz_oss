# GT Card — Go / Caddy Task D
## Blast Radius and Coupling Analysis for `github.com/caddyserver/caddy/v2`

**Written before reading any condition's final answer.**

---

## Task Summary

The task asks for a comprehensive blast-radius and coupling analysis of the root
`github.com/caddyserver/caddy/v2` package before a significant planned refactor.
The deliverables are:

1. Direct and transitive dependents
2. Most heavily-used types/interfaces/functions/constants ("load-bearing" exports)
3. Cycle membership
4. Structural risk indicators (commenting density, file size, dependency count)
5. Test coverage for the highest-risk items
6. Uncertainties requiring runtime verification
7. Files inspected and why

The task instructs: "Your answer should be source-grounded. Do not rely only on naming
conventions or documentation descriptions."

---

## Task Family

**MIXED**

- Structural tier (bundle-addressable): importer count, total edge count, SCC
  membership, risk score, coupling metrics, package dependency enumeration.
- Semantic tier (source-required): which specific exported symbols are referenced by
  the largest number of callers; whether test files cover those symbols; whether
  structural edges correspond to live call paths; source comment density.

A `solo` answer can deliver strong structural-tier content but cannot confirm
which specific exported symbols are most widely used, nor assess test coverage quality.

---

## Ground Truth Anchors

### Structural facts (derivable from bundle / task metadata)

| Fact | Value | Source |
|---|---|---|
| Incoming edges | 37 | Task prompt (hub_summary selection criterion) |
| Total edges | 41 | Task prompt |
| SCC size | 1 | CLAUDE.md anomaly note (confirmed by both pviz and solo) |
| Risk score | 206.9 | CLAUDE.md anomaly note (confirmed by both pviz and solo) |

**SCC=1 interpretation:** The package belongs to a strongly connected component of
size 1, which means it has **no circular import cycles** with other packages in the
analyzed graph. This is the definitive answer to the cycle question.

**37 incoming edges** means at least 37 other files or packages directly import
`github.com/caddyserver/caddy/v2`. As the root module package, virtually all Caddy
submodules and plugins are expected to import it.

### Semantic facts (require source reads to confirm)

**Expected core exported symbols** (standard Caddy v2 root package API — subject to
source verification):

- **Types:** `Module`, `ModuleInfo`, `App`, `Context`, `ModuleMap`,
  `ListenerFunc`, `NetworkAddress`
- **Interfaces:** `Provisioner`, `Validator`, `CleanerUpper`, `Destructor`,
  `App` (interface), `Module` (interface)
- **Functions:** `RegisterModule`, `GetModule`, `GetModules`, `NewContext`,
  `Run`, `Stop`, `AdminHandler`-related
- **Constants/vars:** module registry map, global state

The exact ranking by caller count requires grep-or-bundle symbol-reference data.

### Test coverage

- The `caddy_test.go` file (if it exists) would be the primary test file.
- Whether tests cover the most heavily-imported symbols is a source-read question.
- The root package's test coverage is typically limited because it exports interfaces
  that are tested via their concrete implementations in subpackages.

---

## Cycle Answer (Definitive)

**SCC=1 → No cycles.** `github.com/caddyserver/caddy/v2` is not involved in any
import cycle with other packages in the analyzed graph. A correct answer states this.
An answer that hedges without finding a cycle, or claims a cycle exists without
evidence, is miscalibrated.

---

## Risk Picture

A correct answer should establish:
- Very high incoming-edge count (37) → high blast radius for any breaking change.
- As a hub package with SCC=1, it is a pure dependency (nothing it imports circles
  back to it), but everything downstream of it would be affected.
- Risk score 206.9 is a high absolute figure consistent with its hub role.
- Structural risk indicators: likely large source files, many exported types, broad
  interface surface.

---

## Minimum Correct Answer

1. **Dependents:** At least 37 direct dependents named or enumerable; transitive
   reach extends to all Caddy modules.
2. **Load-bearing symbols:** Core interface types (Module, App, Provisioner,
   Validator, Context) and registration functions (RegisterModule) — identified by
   source read or bundle symbol inventory.
3. **Cycles:** None. SCC=1.
4. **Structural risk:** High — large hub, 37+ importers, risk=206.9.
5. **Test coverage:** Limited direct tests for the root package; coverage depends on
   integration/acceptance tests across the codebase.

---

## Scoring Notes

- An answer that reports SCC=1 (or "no cycles") and risk=206.9 satisfies the
  structural tier fully.
- An answer that names the core exported interfaces/types with source evidence earns
  D2 credit on the semantic tier.
- Solo answers that correctly report structural facts and calibrate uncertainty on
  symbol-level claims are well-scored even if D1 is limited by source unavailability.
- Overclaiming specific test coverage without reading test files penalizes D3.
- The task explicitly prohibits relying only on naming conventions — pure naming
  answers without source reads or bundle evidence should be penalized on D3.
