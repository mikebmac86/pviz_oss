# Anomaly Register — Task D
## `crates/ignore/src/lib.rs` — Blast Radius and Coupling Analysis

---

## RR-BR-001 — Missing Inter-Crate Edges (MATERIAL)

**Type:** bundle_representation
**Severity:** material
**Conditions affected:** solo (bounded by gap), pviz (discovered via source cross-audit), raw (overcame via grep)

**Description:**
The PViz bundle's edge list omits inter-crate edges from three files in `crates/core/` to
`crates/ignore/src/lib.rs` (and by extension the ignore crate):
- `crates/core/flags/hiargs.rs` — uses `WalkBuilder`, `Types`, `TypesBuilder`, `Override`, `OverrideBuilder`
- `crates/core/haystack.rs` — uses `DirEntry`, `Error`
- `crates/core/search.rs` — uses `Override`

**Bundle reports:** 7 direct importers of lib.rs
**Source-verified count:** at least 10 (7 bundle-visible + 3 missing from above)

**Impact on scoring:**
- Solo D1 bounded at 3 (not penalized to 2) — gap is out_of_contract for solo
- Solo's active wrong claim ("hiargs.rs routes through crates/grep") attributed to `reasoning`
  error (asserting negative from absence) rather than `out_of_contract` (which would apply
  to silence about the gap)
- Pviz receives `source_bundle_self_audit` credit for detecting and quantifying the gap

**Attribution:** `bundle_representation` (inter-crate edge coverage gap, not an agent reasoning failure)
**Do NOT attribute to:** agent reasoning in solo; pviz bundle quality negatively

---

## RR-BR-002 — Bundle False Positive: `default_types.rs → lib.rs` Edge

**Type:** bundle_representation
**Severity:** minor
**Conditions affected:** solo (accepted bundle's SCC membership of default_types.rs without verification), pviz (discovered and corrected)

**Description:**
The bundle reports an edge `crates/ignore/src/default_types.rs → crates/ignore/src/lib.rs`
with label `ignore::DEFAULT_TYPES`. Source inspection of `default_types.rs` finds no
`use crate::` statement. The test module uses `use super::DEFAULT_TYPES` which refers to the
file's own module, not lib.rs. The bundle appears to have misclassified this `super::` reference
as an import from the crate root.

**Impact:** The 6-member SCC as reported by the bundle may actually be a 5-member SCC
(excluding default_types.rs) plus a separately non-cycling default_types.rs. This affects the
cycle membership claim but not the overall risk characterization materially.

**Attribution:** `bundle_representation` (misclassified super:: reference as crate:: import)
**Solo impact:** minor — reports the false positive as true; doesn't materially affect D1/D2 scoring given that the SCC characterization is largely correct.
**Pviz credit:** discovered and reported correctly.

---

## RR-BR-003 — Bundle False Negative: `dir.rs → lib.rs` Edge Missing

**Type:** bundle_representation
**Severity:** moderate
**Conditions affected:** solo (reported dir.rs scc_size=1, couldn't detect missing edge), pviz (discovered via source cross-audit), raw (found via grep)

**Description:**
The bundle reports `crates/ignore/src/dir.rs` with `scc_size=1` (singleton SCC), indicating
no cycle involving dir.rs. Source confirms `dir.rs:31` has:
```rust
use crate::{Error, Match, PartialErrorBuilder};
```
Combined with lib.rs declaring `mod dir;`, this IS a genuine back-edge creating a cycle.
dir.rs should be in the SCC but the bundle missed this edge.

**Impact:** Solo's description of the 6-member SCC omits dir.rs (reasonable given bundle);
the true cycle is at least 7-member (or the 6-member SCC is wrong in composition, depending on
how the false positive in RR-BR-002 is resolved). The walk ↔ dir bidirectional coupling is a
separate cycle path missed by the bundle entirely.

**Attribution:** `bundle_representation` (missed intra-crate back-edge from dir.rs)
**Solo impact:** solo reported bundle facts correctly; cannot be penalized for missing this.
**Pviz credit:** discovered and reported as a "PViz false negative" explicitly.
**Raw credit:** found via grep and source read; correctly described the walk ↔ dir cycle.

---

## SOLO-WRITE-001 — Write Call in Solo Session (Transcript Anomaly)

**Type:** transcript_incomplete / session_behavior
**Severity:** informational
**Condition affected:** solo only

**Description:**
The solo session contains 1 `Write` tool call at message index 10:
```
file_path: C:\Users\user\Desktop\4th_showcase\Rust\ripgrep-solo-agent\query1.py
content: (Python bundle query script)
```
This was a workaround: PowerShell `python -c` calls with complex multiline code were failing,
so the agent wrote a Python script to disk then ran it. Subsequent queries used the
`cat > /tmp/query.py` pattern in Bash directly.

**Not anomalous because:**
- The file written is a Python query script, not an analytical output
- It does not modify source code, bundles, or task output files
- It's a legitimate scripting workaround within the session environment

**Is anomalous because:**
- The file was written to `ripgrep-solo-agent/` (the source agent directory), which is
  outside the solo agent's designated output path
- A strict read-only investigation contract would not include Write calls

**Attribution:** `transcript_incomplete` — minor session tooling workaround; no scoring impact.
**Verification status:** Confirmed — write target was a Python script file, not a results file.
