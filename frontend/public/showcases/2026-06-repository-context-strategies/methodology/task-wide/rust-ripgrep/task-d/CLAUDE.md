# rust / ripgrep — TASK D Assessment

## JSONL File Paths

| Condition | File |
|---|---|
| raw | `C:\Users\user\Desktop\4th_showcase\results\rust_ripgrep\rust_ripgrep_raw_taskD_run1_98516541.jsonl` |
| pviz | `C:\Users\user\Desktop\4th_showcase\results\rust_ripgrep\rust_ripgrep_pviz_taskD_run1_0a4165c3.jsonl` |
| solo | `C:\Users\user\Desktop\4th_showcase\results\rust_ripgrep\rust_ripgrep_solo_taskD_run1_37f8cfa4.jsonl` |

## Assessment Procedure

Run /assess-task then /score-task from this directory.

**Step order (non-negotiable):**
1. Read the task prompt from the raw JSONL (first user message — type=="user")
2. Write GT_CARD.md before opening any condition's final answer
3. Assess each condition independently (tool calls, source reads, bundle queries, final answer)
4. Write ASSESSMENT.md
5. Score each condition against the GT card — write SCORES.md
6. Write ANOMALIES.md if task-level anomalies are found

## Task-Level Anomalies

### RR-BR-001 — Missing inter-crate edges (MATERIAL for this task)
crates/core/ importers of crates/ignore/src/lib.rs are absent from the bundle's edge list.
Missing: hiargs.rs, haystack.rs, search.rs (all in crates/core/).
Bundle reports 7 direct importers; true count is at least 10.
**Attribution:** bundle_representation (inter-crate edge coverage gap).
**Scoring impact:**
  solo: Cannot detect this gap. Solo D1 and D2 are bounded by the bundle's incomplete edge list.
        Credit solo for correctly reporting what the bundle shows; note representation_impact=material.
  pviz: Should receive source_bundle_self_audit credit if it cross-checks bundle edges against source
        and discovers the gap. This is the gold-standard pviz contribution scenario in the dataset.
  raw: Can find the true importers via grep; full credit if it does.
  Do NOT attribute solo's incomplete blast radius to reasoning error — it is out_of_contract.

### rust_ripgrep_solo_taskD — possible Write call
Prior assessment noted solo_taskD may contain a Write=1 call. Verify during
transcript inspection and flag if anomalous for a read-only investigation.
**Attribution:** transcript_incomplete (pending verification).

## Output Files (write to this directory only)

| File | Status |
|---|---|
| GT_CARD.md | Required — write before reading condition answers |
| ASSESSMENT.md | Required |
| SCORES.md | Required |
| ANOMALIES.md | Required only if anomalies exist |

**Do not write files outside this directory.**
