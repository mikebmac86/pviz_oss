# Anomaly Register — Task B
## Trace Bridging an External Future/Callback Into a Coroutine
## Kotlin / kotlinx.coroutines

---

## KK-BR-002 — Missing Test Nodes in Bundle (MATERIAL for this task)

**Type:** bundle_representation
**Severity:** material
**Conditions affected:** solo (bounded by gap), pviz (not affected — source available), raw (not affected)

**Description:**
Test file nodes for the Flow API are not fully indexed in the PViz bundle for
kotlinx.coroutines. Specifically, test coverage for the coroutine bridging mechanisms
(e.g., `CompletableFutureTest`, `FutureAwaitTest`) is absent or incomplete from the
bundle's node list. Solo cannot answer test-coverage questions from bundle data alone
for this task.

**Impact on scoring:**
- Solo D1/D2 gaps related to test coverage are out_of_contract — do not penalize.
- If solo explicitly states the bundle does not represent test coverage for this task,
  credit that as correct calibration (D3 solo credit rule applies).
- Pviz and raw are unaffected: source-based conditions can read test files directly.

**Attribution:** `bundle_representation` (incomplete test node indexing for coroutine
integration tests — not an agent reasoning failure)
**Do NOT attribute to:** solo reasoning; bundle quality in pviz or raw conditions

---

*Note: This anomaly was pre-identified in task_B/CLAUDE.md and the language-level
kotlin_kotlinx/CLAUDE.md (KK-BR-002). No additional task-level anomalies observed.*
