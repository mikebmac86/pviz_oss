# Anomaly Register — Ruby/Huginn Task C

---

## TC-C-001 — RH-MH-001 propagates to pviz (bundle environment failure)

**Type:** `metadata_harness` / `transcript_incomplete`
**Severity:** D4 impact (pviz only)
**Condition affected:** pviz

**Description:**  
Per language-level anomaly RH-MH-001, python3 was not in the Bash PATH and node.js had a buffer overflow reading the full bundle JSON. The pviz_taskC session adapted by using PowerShell's `ConvertFrom-Json` cmdlet to parse the bundle. This worked for most index traversals but introduced significant friction: 25+ query iterations were required, many returning empty results due to wrong field names (e.g., `.from`/`.to` vs `.src`/`.dst` on edges) or incorrect index paths before finding the right access pattern.

**Impact on scoring:**  
- D4 scored at 1 for pviz (disproportionate bundle overhead relative to useful output). Scored relative to achievement given the constraint, not pure footprint.
- D1, D2, D3, D5 unaffected — source reads compensated and the final answer is fully correct.

**Attribution:** `metadata_harness` (tool environment constraint). NOT attributed to bundle representation quality or agent reasoning failure.

---

## TC-C-002 — pviz bundle edge representation insufficient for scheduling call chains

**Type:** `bundle_representation`
**Severity:** minor (worked around via source reads)
**Condition affected:** pviz

**Description:**  
When the pviz session queried the bundle's `edges` for call relationships involving scheduling files (`huginn_scheduler`, `agent_check_job`, etc.), the results were largely empty even after correcting the field names (`.src`/`.dst`). Similarly, `calls.calls_by_method` for targeted scheduling methods returned no usable data. This is consistent with what the solo session also found for call-chain edge data: the bundle's structural edges connect files by import/require rather than by call path for this codebase.

**Impact:**  
- pviz could not use edges or calls to orient toward source files more efficiently. Source reads were required for all behavioral claims, same as raw.
- solo was partially impacted (calls_by_method DID work for solo — confidence scores were reported — suggesting different access path or timing). The discrepancy may reflect bundle query method differences (Python json.load vs. PowerShell ConvertFrom-Json).

**Attribution:** `bundle_representation` — edge data for cross-file call relationships is sparse for the scheduling subsystem in this bundle.

---

## TC-C-003 — Raw session initial path navigation overhead

**Type:** `metadata_harness`
**Severity:** negligible
**Condition affected:** raw

**Description:**  
The raw session's working directory was `huginn-raw-agent\` but source files were under `huginn-raw-agent\raw source files\` (not `source\`). The session made 3 failed path attempts before discovering the correct directory. This is a harness/environment setup artifact — the session recovered quickly and all subsequent reads were correctly targeted.

**Impact:** 3 extra round-trips (~2 minutes delay). D4 not significantly affected. No scoring change warranted beyond the D4=2 minor surplus already noted.

**Attribution:** `metadata_harness`. Not an agent reasoning failure — it systematically explored to find the source root.

---

## TC-C-004 — Solo bundle limitation: Event#possibly_propagate not represented in call chains

**Type:** `bundle_representation`
**Severity:** minor (correctly flagged as unknown)
**Condition affected:** solo

**Description:**  
The solo session's bundle queries for `calls_by_method` and `callers_by_candidate` did not surface the `Event#possibly_propagate` after_create call chain or the `propagate_immediately` flag semantics. These are behavioral facts embedded in source method bodies (Agent model and Event model) that the bundle's static analysis either did not extract or did not record as call entries.

The solo session correctly identified this gap: Open Questions #7 asks "Are there additional hooks or observers on Event creation that trigger propagation immediately?" — indicating the session suspected an immediate path but could not confirm it.

**Impact:**  
- D1 score: 3 (not 4) — immediate propagation path is a material component of the answer to "How does downstream propagation work?"
- D2 score: 2 (not 3) — possibly_propagate/propagate_immediately is one of the critical behavioral mechanisms
- Correctly attributed to `representation_impact: minor` (main batched propagation path was well-represented; only the immediate path was missing)

**Attribution:** `bundle_representation`. The agent reasoned correctly within bundle constraints; the gap is a static analysis limitation on callback body semantics.
