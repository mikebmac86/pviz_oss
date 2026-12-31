# Anomalies — Python / Textual — Task C

---

## PT-C-01 — pviz Task C Wall Time vs API Time Discrepancy

**Condition:** pviz  
**File:** `python_textual_pviz_taskC_run1_9151c515.jsonl`  
**Type:** metadata_harness (user idle time)

**Observation:**  
Wall time for `python_textual_pviz_taskC_run1_9151c515.jsonl` = 53m 18s  
API time (sum of assistant message usage.input_tokens + output_tokens time) = 4m 0s

**Explanation:**  
The assessor stepped away during this session. The wall time includes idle time between user prompt submission and session resumption. The API time reflects actual model compute time.

**Impact on scoring:**  
D4 (Evidence Efficiency) was scored on tool-call counts and file-read counts only. Wall time was not used for any D4 comparison. No score adjustment required.

**Attribution:** metadata_harness — not a bundle representation issue or agent reasoning failure.

**Resolution:** Use API time (4m 0s) as the duration metric for this session. Documented in `python_textual/CLAUDE.md` under Bundle Notes.

---

## PT-C-02 — NOTE FOR THIS CONDITION Prefix in Solo Prompt

**Condition:** solo  
**File:** `python_textual_solo_taskC_run1_329342e8.jsonl`  
**Type:** prompt_protocol (harness artifact)

**Observation:**  
The solo condition's user message is prepended with a NOTE FOR THIS CONDITION block that explicitly instructs the agent to use bundle-only mode and disregard source-access instructions. This is a known harness artifact (skill-vocabulary asymmetry).

**Impact:**  
The prefix correctly aligned the solo agent to bundle-only behavior. The agent appropriately did not attempt to read source files. The prefix did not hint at the answer content and did not differentially advantage or disadvantage this condition relative to the task. The `postfix_sensitivity` rating is **medium** only because the prefix introduced explicit behavioral framing that may not appear in all solo sessions across other languages.

**Attribution:** prompt_protocol — this is a known harness methodology artifact. Not a bundle representation issue or agent reasoning failure.
