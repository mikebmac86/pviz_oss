# Anomalies — Go / Caddy Task D

---

## GC-TD-A001 — Bundle encode/gzip/zstd SCC may represent test-package artifact

**Type:** bundle_representation (representation_impact: minor)

**What was observed:**  
Both pviz and solo conditions found an SCC of size 3 in the bundle involving
`encode`, `encode/gzip`, and `encode/zstd` packages. The bundle's `summary.cycles`
and SCC-size fields report this as a structural cycle.

**Why this is potentially anomalous:**  
Go prohibits true circular imports at compile time. A real compile-time circular
dependency among these packages would make the Caddy codebase non-buildable.
The most likely explanation is that the bundle parser includes `_test.go` file
edges in the dependency graph or collapses external test packages (`encode_test`)
with their subject package, creating apparent cycles that don't exist in production
build paths.

**Attribution:** `bundle_representation` — this is a property of how the bundle
parser represents test-file import edges, not an agent reasoning failure.

**Both pviz and solo correctly flagged this:** Both conditions explicitly noted
"this may be a test-package artifact in Go" and recommended source verification.
This is appropriate calibration.

**Impact on scoring:** Noted in D3 calibration (correctly hedged by pviz and solo).
Does not affect D1 or D2 for those conditions. Raw missed this cycle entirely
(attribution: `source_evidence` — raw would need additional grep work to find repo-wide
cycles, which it did not perform).

---

## GC-TD-A002 — Bundle `summary.testing.test_files=1` is per-node, not repo total

**Type:** bundle_representation (representation_impact: minor)

**What was observed:**  
The pviz condition reported `summary.testing: test_files=1, source_files=47` from
a bundle query. The pviz final answer cites `test_to_source_ratio=0.021` and appears
to treat `test_files=1` as a caddy/v2 node-level metric.

**Why this matters:**  
If `test_files=1` refers to a repo-level testing metric rather than a per-node metric,
the `test_to_source_ratio=0.021` could be misleading (1 test file vs 47 source files
across the repo). However, at node level, `caddy/v2` as a package node has several
test files (`caddy_test.go`, `modules_test.go`, `context_test.go`, etc.), so the
per-node `test_files=1` would appear to undercount.

**Likely explanation:**  
The bundle's `testing` section under `summary` may aggregate across a different scope
(e.g., counting test *suites* or test *nodes* rather than individual test files), or
the metric may be specific to the bundle's definition of a "test file node" vs. test
functions. The raw condition found 7 test files in the root package via direct `ls`.

**Attribution:** `bundle_representation` — the metric semantics are unclear from
the bundle schema alone. This is a representation-transparency limitation.

**Impact on scoring:** Neither condition was penalized for citing the bundle's
`test_to_source_ratio`; the ratio's interpretation was not conclusively wrong, and
the test gap conclusion (lifecycle functions not unit-tested) was validated by source
reads in pviz.

---

## No harness-era anomalies

Task D is post-fix era. Meta.json figures are reliable. No cache-read token summing
error applies. No subagent delegation detected in any condition. No skill-vocabulary
asymmetry identified that would differentially hint at the answer.
