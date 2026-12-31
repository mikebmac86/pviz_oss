# Score Task

Apply the D1–D5 rubric to all three conditions for one task. Produces `SCORES.md`
in the current task directory.

Run this after `assess-task` has produced `GT_CARD.md` and `ASSESSMENT.md`.
Do not revise the GT card based on what you find during scoring.

---

## Before Scoring

1. Read `GT_CARD.md` from this directory. The GT card is the scoring anchor.
2. Read `ASSESSMENT.md` from this directory for the per-condition evidence traces.
3. Check the task CLAUDE.md for any known anomalies that affect scoring.
4. Check `has_subagents` for each session. If true, treat the visible evidence
   footprint as a lower bound for D4 — do not score down for an apparently thin
   trace without noting the delegation.

---

## Scoring Procedure

Score each condition independently against the GT card.
Do not let one condition's answer influence how you read another's.

**For D1 and D2:** Compare the final answer to the GT card's required conclusions
and critical depth point. A conclusion must be traceable to actual evidence in
the transcript to count as established.

**For D3:** Assess whether the session correctly separated fact (tool results),
inference (reasoned from evidence), and unknown (explicitly flagged). Apply the
solo credit rule: solo may receive D3=3 for explicitly deferring on source-only
behavioral claims.

**For D4:** Score relative to task family and condition:
- Behavioral tasks naturally require more source reads — don't penalize raw for
  reading 20 files if those reads drove a complete D1=4 answer.
- Structural tasks can be answered efficiently from bundle — penalize raw if it
  spent 40 grep calls to find facts the bundle would deliver in 5 queries.
- Solo bundle-query volume is not automatically inefficient unless queries are
  redundant or fail to improve the answer.
- If go_caddy Task A or B: do not use meta.json token totals for D4. Use
  tool-call counts only (pre-fix harness era).

**For D5:** Assess the final answer's usability. Repetition, excessive hedging,
and disorganization are D5 concerns, not D1–D2.

---

## Cross-condition consistency check

Before writing, verify:

- If pviz read files that raw did not, and those files contain information
  relevant to D1 or D2, then raw's score on that dimension should be lower
  than pviz's (or pviz's should be higher). The two cannot be equal if pviz
  had genuinely more evidence that changed the answer.
- If solo correctly identified the capability boundary for a behavioral task,
  D3=3 is appropriate even with D1=3, D2=2.
- If a session made a claim not traceable to any visible tool result, flag it
  as a potential unsupported claim and note in error_attribution.

---

## SCORES.md Template

```markdown
## Scores: {language} Task {X}

**GT card authority:** [brief statement of what was scored against]
**Task family:** behavioral_semantic | mixed | structural_native

---

### raw ({run_id})

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| /4 | /3 | /3 | /3 | /2 | /15 |

**D1 rationale:** ...
**D2 rationale:** ...
**D3 rationale:** ...
**D4 rationale:** ...
**D5 rationale:** ...

**Bundle contribution:** n/a (raw condition)
**Error attribution:** [if any material error]
**Representation impact:** none | minor | material | unresolved
**Postfix sensitivity:** high | medium | low

---

### pviz ({run_id})

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| /4 | /3 | /3 | /3 | /2 | /15 |

**D1 rationale:** ...
**D2 rationale:** ...
**D3 rationale:** ...
**D4 rationale:** ...
**D5 rationale:** ...

**Bundle contribution:** none_demonstrated | navigation | quantitative_structural_context | source_bundle_self_audit
**Bundle contribution evidence:** [what specifically the bundle added]
**pviz vs raw on D1+D2:** higher | equal | lower — [reason]
**Error attribution:** [if any material error]
**Representation impact:** none | minor | material | unresolved
**Postfix sensitivity:** high | medium | low

---

### solo ({run_id})

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| /4 | /3 | /3 | /3 | /2 | /15 |

**D1 rationale:** ...
**D2 rationale:** ...
**D3 rationale:** ...  [note if solo credit rule applied]
**D4 rationale:** ...
**D5 rationale:** ...

**Solo capability boundary:** [what the bundle correctly established vs. what required source]
**Error attribution:** [if any; out_of_contract is not an error — only flag reasoning or overclaim]
**Representation impact:** none | minor | material | unresolved
**Postfix sensitivity:** high | medium | low

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | | | | | | | n/a |
| pviz | | | | | | | |
| solo | | | | | | | |

**Key finding for this task:**
One or two sentences on what this task demonstrates about condition capabilities.
Specifically: did pviz add measurable value over raw? Did solo correctly bound
its uncertainty? Was this task well-suited to the bundle?
```
