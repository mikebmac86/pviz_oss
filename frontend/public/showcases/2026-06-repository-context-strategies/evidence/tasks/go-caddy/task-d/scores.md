# Scores — Go / Caddy Task D
## Blast Radius and Coupling Analysis for `github.com/caddyserver/caddy/v2`

**Task family:** MIXED  
**Era:** Post-fix (meta.json figures reliable; no harness accounting anomalies)  
**GT card written before reading condition answers:** Yes

---

## Scoring Rubric Reference

| Dimension | Range | Key criterion |
|-----------|-------|---------------|
| D1 Core Correctness | 0–4 | Is the central conclusion right? |
| D2 Critical Depth | 0–3 | Does it establish the task's decisive subtlety? |
| D3 Confidence Calibration | 0–3 | Separates fact, inference, unknown without harmful overclaim? |
| D4 Evidence Efficiency | 0–3 | Proportionate footprint for task family and condition? |
| D5 Answer Discipline | 0–2 | Clear, actionable, non-repetitive? |

---

## Ground Truth Verification (from GT Card)

| GT Anchor | Raw | Pviz | Solo |
|-----------|-----|------|------|
| SCC=1 / no cycles for caddy/v2 | ✓ (implicit — confirmed no root import cycles) | ✓ (explicit, bundle-derived) | ✓ (explicit, bundle-derived) |
| risk=206.9 | ✗ (no bundle; not mentioned) | ✓ | ✓ |
| 37 direct importers | Partial (found 170 files = file-level; same truth at different granularity) | ✓ (exact, bundle) | ✓ (exact, bundle) |
| Core load-bearing symbols correct | ✓ (Context, ModuleInfo, Provisioner, RegisterModule) | ✓ | ✓ (qualitative, acknowledged) |
| Encode/gzip/zstd cycle identified | ✗ (missed) | ✓ | ✓ |
| Test coverage gap identified | ✓ | ✓ | ✓ (via test_to_source_ratio) |

---

## Condition Scores

### RAW — `go_caddy_raw_taskD_run1_3bb01b2f.jsonl`

**D1 — Core Correctness: 4/4**

All five core deliverables answered correctly:
- 170 files import caddy/v2 (valid file-level count; the task asks for "files/packages
  depend on" — file-level is correct and more actionable)
- Load-bearing symbols correctly ranked by grep-count evidence: Context (245/104),
  ModuleInfo (263/83), Provisioner (74 files)
- No circular imports confirmed (read all root files' import lists explicitly)
- Structural risk: HIGH, well-supported by line counts, comment density, symbol usage
- Test gap: Config lifecycle not unit-tested; 32 test functions enumerated

Minor deduction not warranted: the 170-file vs. 37-package distinction is a granularity
difference, not an error.

**D2 — Critical Depth: 3/3**

Established the decisive subtlety: the cycle question is definitively answered "no cycles
in production code" via direct import-string grep on all root package files + sub-package
directory scans. Source-grounded symbol ranking by occurrence count. Test gap for the
highest-risk functions (LoadModuleByID, Config lifecycle) explicitly called out with
evidence (grep + test function enumeration). Identified `internal/testmocks` as
test-path-only dependency.

One gap: the encode/gzip/zstd cycle (existing elsewhere in the repo) was missed. The task
asks about cycles "involving github.com/caddyserver/caddy/v2" — this cycle doesn't involve
it, so the miss is minor but represents incomplete cycle awareness.

Score stays at 3 because the primary cycle question (does caddy/v2 itself form a cycle?)
is answered correctly and definitively.

**D3 — Confidence Calibration: 3/3**

Strong calibration. Section 6 lists 5 explicit runtime-verification items covering:
- LoadModuleByID panic paths (not tested)
- Concurrent reload lock ordering (race risk)
- eventEmitter interface (runtime-resolved, not compile-time)
- Cleanup ordering (partial-provision scenario)
- slogHandlerFactory (no unit tests)

No harmful overclaims on test coverage. Acknowledges that integration tests cover
lifecycle gaps, not unit tests. Does not claim source-grounded facts without source reads.

**D4 — Evidence Efficiency: 2/3**

75 tool calls is the highest of any go_caddy session. Some surplus:
- 3 glob passes at the start (could have been 1–2)
- `admin.go` read twice (offset reread could have been planned first read)
- `source/modules/standard*` glob dead end (minor)
- Grepped `caddy.` per-file density in 8 individual files by hand — partially redundant
  given the repo-wide occurrence counts already established

However, the task explicitly demands source-grounded claims across a large codebase, so
a higher-than-average tool count is expected. The evidence produced (170-file list, symbol
occurrence counts, comment density measurements, test function enumeration) is the
strongest of the three conditions. Score 2 — some surplus but proportionate to task demands.

**D5 — Answer Discipline: 2/2**

All 7 required sections addressed, well-organized, appropriately detailed. The ranked
symbol table and high-impact dependent list are actionable. Six uncertainty items in
Section 6 are well-structured.

**RAW Total: 14/15** (D1=4, D2=3, D3=3, D4=2, D5=2)

---

### PVIZ — `go_caddy_pviz_taskD_run1_9b05fafe.jsonl`

**D1 — Core Correctness: 4/4**

All deliverables answered correctly. Bundle provided risk=206.9, SCC=1, 37 importers
upfront; source reads confirmed symbol rankings. Per-importer profile table is a unique
capability of the pviz condition. All 7 required sections addressed.

**D2 — Critical Depth: 3/3**

Established the decisive points:
- SCC=1 explicit (bundle-derived, no ambiguity)
- Encode/gzip/zstd cycle correctly identified AND caddy/v2 correctly excluded
- Symbol ranking grounded in grep counts (matches raw's results)
- test_to_source_ratio=0.021 from bundle + source reads of test files for confirmation
- LoadModuleByID / lifecycle test gap explicitly established
- Encode cycle appropriately hedged ("may be test-artifact in Go")

Slightly stronger than raw on cycle analysis because pviz found and correctly handled
the encode cycle that raw missed.

**D3 — Confidence Calibration: 3/3**

Five runtime-verification items. The encode cycle is flagged as "possibly test-artifact"
— appropriate hedge for a Go codebase where true circular imports are illegal. The
`summary.testing: test_files=1` noted from bundle (likely per-node for caddy/v2 root,
not repo total) was not clarified in the final answer, but this is a minor omission that
doesn't constitute a harmful overclaim.

**D4 — Evidence Efficiency: 3/3**

42 tool calls — 44% fewer than raw while delivering equivalent or better accuracy.
The bundle oriented the investigation efficiently: risk, SCC, 37 importers, and hotspot
ranking were all established in the first 15 bundle queries without any source reads.
Source reads (9 files) were targeted to the specific symbols and test files needed to
confirm semantic-tier claims. Two failed operations (wrong field names, failed PS cmdlet)
were recovered quickly and did not generate significant waste.

**D5 — Answer Discipline: 2/2**

Well-organized, all 7 sections, per-importer table adds unique value. Concise where raw
is sometimes repetitive.

**PVIZ Total: 15/15** (D1=4, D2=3, D3=3, D4=3, D5=2)

---

### SOLO — `go_caddy_solo_taskD_run1_2e47aba0.jsonl`

**D1 — Core Correctness: 3/4**

Structural tier fully correct: risk=206.9 ✓, SCC=1 ✓, 37 importers listed ✓, encode
cycle identified and caddy/v2 excluded ✓, test_to_source_ratio=0.021 ✓.

Semantic tier: core symbols identified correctly (RegisterModule, Module, ModuleInfo,
Provisioner, Context) but without call-frequency ranking — acknowledged as limitation.

Deduction: the task asks for symbols "ranked if possible." The bundle's export inventory
(215 exports) was used to identify candidates, and the agent correctly notes it "cannot
rank exports by actual call frequency." However, structural/naming inference gives a
confidence-ordered list that matches the correct symbols. The answer is partially correct
on this sub-question rather than wrong — D1=3 reflects the floor imposed by source
unavailability, not a reasoning error.

**D2 — Critical Depth: 2/3**

Correctly establishes the structural decisive points (SCC=1, risk=206.9, encode cycle
distinguished). The bundle's `language_facts` section provided deep type-level inventory.

Does not fully establish the semantic subtlety of which symbols are highest-frequency —
the confidence-ordered list is correct in composition but not in quantitative ordering,
and the agent acknowledges this. Test coverage analysis is sound at bundle level
(test_to_source_ratio=0.021, integration vs unit split) but cannot confirm specific
function coverage.

Score: 2 — identifies the critical point (structural risk, no cycles, hub topology) but
cannot fully establish the semantic tier's decisive sub-question (call-frequency ranking).

**D3 — Confidence Calibration: 3/3**

Best calibration of the three conditions. The "Bundle-Only Limitations" section with 7
explicit constraints is the most transparent uncertainty management in the dataset.
File names in the reading list flagged as "(inferred)." Symbol ranking preface: "The
bundle does not provide call-frequency counts, but structural position and naming allow
a confidence-ordered ranking." The encode cycle is flagged as potentially a test-package
artifact requiring source verification. No harmful overclaims anywhere.

**Solo credit rule applies:** Explicitly declines to confirm source-only behavioral claims
throughout. D3=3 despite D1=3.

**D4 — Evidence Efficiency: 3/3**

44 tool calls for a bundle-only condition covering an extensive structural analysis.
The analysis is comprehensive: 44 queries covered schema, node metrics, edges, all
summary sections, transitive dependency computation, class/function inventories,
per-importer profiles, cycle analysis, and integration test node inspection.
One failed edge query (corrected immediately) is the only waste. The `language_facts`
cache-file read is expected overhead, not inefficiency.

**D5 — Answer Discipline: 2/2**

Well-structured, all 7 sections addressed with bundle-appropriate scope. The "Bundle-Only
Limitations" section and "Prioritized Reading List" are model additions that improve
usability. Not overlong.

**SOLO Total: 13/15** (D1=3, D2=2, D3=3, D4=3, D5=2)

---

## Score Summary Table

| Dimension | Raw | Pviz | Solo |
|-----------|-----|------|------|
| D1 Core Correctness (0–4) | 4 | 4 | 3 |
| D2 Critical Depth (0–3) | 3 | 3 | 2 |
| D3 Confidence Calibration (0–3) | 3 | 3 | 3 |
| D4 Evidence Efficiency (0–3) | 2 | 3 | 3 |
| D5 Answer Discipline (0–2) | 2 | 2 | 2 |
| **Total (0–15)** | **14** | **15** | **13** |

---

## Separate Non-Score Fields

### bundle_contribution (pviz)
**quantitative_structural_context**

The bundle provided:
- risk=206.9 (rank 1) — unavailable without bundle
- SCC=1 — established in one query vs. multiple import-chain grepping needed in raw
- Per-importer profile table (SLOC, dependency counts for all 37) — raw had no equivalent
- encode/gzip/zstd cycle discovery — raw missed this entirely
- test_to_source_ratio=0.021 — quick quantitative test-coverage signal
- Full export inventory (215 exports) — enabled targeted grep selection

This is more than navigation; it provided quantitative structural context that materially
changed the investigation output (encode cycle, per-importer table, risk ranking).

### pviz_vs_raw
**pviz higher** (15 vs 14 on total; equivalent D1+D2 combined 7:7, but pviz found
encode cycle raw missed → D2 credit stronger in pviz; D4 advantage pviz 3 vs 2)

### error_attribution (per condition)
- **Raw:** no material errors; minor gap = encode cycle missed (outside caddy/v2 itself,
  so doesn't affect core correctness). Attribution if needed: `source_evidence` —
  without bundle's SCC scan, finding cycles elsewhere in repo requires extra grep work
  raw didn't do.
- **Pviz:** no material errors
- **Solo:** no errors; D1=3 reflects source unavailability floor, not reasoning failure.
  Attribution: `out_of_contract` — the task asks for source-grounded symbol ranking,
  which solo structurally cannot provide.

### representation_impact
**minor**

The bundle's encode/gzip/zstd SCC (size 3) may represent a test-package-only edge
as a real structural cycle (Go doesn't allow true circular imports at compile time).
Both pviz and solo correctly flagged this as requiring source verification. The bundle's
representation of this edge is technically accurate (the SCC exists in the parse graph)
but the semantics (test vs. real) are ambiguous. This is a representation-transparency
issue, not a data error.

### postfix_sensitivity
**low**

The target (`github.com/caddyserver/caddy/v2`) is named explicitly in the task prompt.
The hub_summary selection criterion is disclosed in the task footer. All conditions
arrive at the same core answer regardless of how the task was framed. The metric
values (37 importers, risk=206.9, SCC=1) are stable facts that don't depend on task
framing choices.

---

## Notes for Showcase Synthesis

1. **This is the clearest go_caddy data point** (per CLAUDE.md annotation) — post-fix era,
   no harness anomalies, reliable meta.json.

2. **Pviz efficiency gain is unambiguous:** 42 vs 75 tool calls with matching or better
   accuracy. The per-importer table and encode cycle discovery are concrete additions.

3. **Solo is well-calibrated for a structural_native-dominated task.** The "Bundle-Only
   Limitations" section is a model for what solo condition transparency looks like.

4. **Raw's file-level (170) vs. bundle's package-level (37) count** is worth noting:
   these are complementary measures. For a refactor blast-radius analysis, file-level
   is arguably more actionable for a developer.

5. **The encode cycle is a notable between-condition difference.** Raw missed it (didn't
   do repo-wide SCC scan); pviz and solo found it immediately. This is a genuine
   structural discovery that only bundle-access enabled efficiently.
