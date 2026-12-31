# Synthesize Language

Combine the four completed task assessments for one language into a language-level
summary. Run this after all four task directories contain completed SCORES.md files.

Write output to the language directory as `LANGUAGE_SUMMARY.md`.

---

## Before Synthesizing

1. Read `SCORES.md` from task_A, task_B, task_C, task_D.
2. Read `ASSESSMENT.md` from each task to recall the cross-condition comparison sections.
3. Read `ANOMALIES.md` from any task that has one.
4. Read the language-level `CLAUDE.md` for language-specific anomaly context.

Do not re-read the original JSONL files at this stage — all facts should already
be in the per-task output files.

---

## What to Synthesize

### Score aggregation
Build a score table across all 4 tasks × 3 conditions. Include totals and averages.
Identify the highest and lowest scoring sessions.

### Bundle contribution pattern
For this language, did pviz consistently contribute? In which task families?
Report the contribution type for each pviz session (from SCORES.md bundle_contribution fields).
Note if pviz scored higher, equal, or lower than raw on D1+D2 for each task.

### Solo capability boundary
What structural facts could solo reliably establish for this language's tasks?
What required source handoff? Where did solo correctly bound its uncertainty?

### Anomaly impact
Summarize which anomalies materially affected scores and how they were attributed.
Note any anomalies that remain unresolved.

### Task-family alignment
Classify each of the 4 tasks by family (behavioral_semantic / mixed / structural_native).
Describe whether the family classification was predictive of condition performance.

---

## LANGUAGE_SUMMARY.md Template

```markdown
## Language Summary: {language} / {repo}

**Tasks assessed:** A, B, C, D
**Conditions:** raw, pviz, solo
**Sessions:** 12

---

### Score Table

| Task | Family | raw D1+D2 | pviz D1+D2 | solo D1+D2 | raw Total | pviz Total | solo Total |
|---|---|---|---|---|---|---|---|
| A | | | | | | | |
| B | | | | | | | |
| C | | | | | | | |
| D | | | | | | | |
| **Mean** | | | | | | | |

---

### Bundle Contribution Summary

| Task | Bundle contribution | pviz vs raw (D1+D2) | Notes |
|---|---|---|---|
| A | | | |
| B | | | |
| C | | | |
| D | | | |

**Pattern:** [one or two sentences on the bundle contribution pattern across tasks]

---

### Solo Capability Boundary

**What solo reliably established:**
- ...

**What required source handoff:**
- ...

**Correctly bounded uncertainty:** [yes / partial / overclaimed]

---

### Anomaly Impact

| Anomaly | Tasks affected | Attribution | Score impact |
|---|---|---|---|
| | | | |

---

### Key Finding for this Language

Two to four sentences. What does this language's set of 12 sessions demonstrate
about condition capabilities? What is distinctive about this language compared
to the broader dataset? What is the most actionable finding for the showcase?
```
