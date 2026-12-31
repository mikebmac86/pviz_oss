# 4th Showcase — Per-Task Assessment Workspace

## What This Workspace Is

This directory contains the restructured assessment of 84 completed benchmark sessions.
Assessment proceeds **per-task** (one task across all three conditions) rather than
per-language, to prevent GT card contamination from cross-condition anchoring.

Each task directory is a self-contained assessment unit. Sessions initiated from within
a task directory should write outputs only to that directory.

## Source Data

Original JSONL transcripts live in:
```
C:\Users\user\Desktop\4th_showcase\results\{language}\
```
Read them; do not modify them. Write outputs only to the current task directory.

## Assessment Step Order (non-negotiable)

1. **Read the task prompt.** Extract the first user message from any one of the three
   condition JSONLs. This is the ground truth for what was asked — do not infer from
   the task label alone.

2. **Write the GT card.** Before opening any condition's final answer, write
   `GT_CARD.md`. The card must be grounded in the task prompt and, where possible,
   source code — not in what any condition answered.

3. **Assess each condition independently.** Read raw, pviz, and solo one at a time.
   For each: extract tool calls, source files read, bundle queries, final answer,
   explicit uncertainty statements, and any anomalies.

4. **Score each condition against the GT card.** Apply D1–D5 after all three are
   assessed. Do not revise the GT card based on what a condition found.

5. **Write outputs** to the task directory: `GT_CARD.md`, `ASSESSMENT.md`, `SCORES.md`,
   and `ANOMALIES.md` if anomalies exist.

## Task Families

| Family | Description | Solo ceiling |
|---|---|---|
| `behavioral_semantic` | Requires method bodies, call ordering, semantic constraints, concurrency | Architecture orientation; cannot confirm behavioral facts |
| `mixed` | Structural evidence useful; source decides a key conclusion | Strong structural answer; behavioral tier requires source handoff |
| `structural_native` | Answer is graph metrics, importers, SCC, risk scores | Near-complete for well-represented nodes |

Determine the task family from the prompt, not from a prior assessment.

## Scoring Rubric

### D1 — Core Correctness (0–4)
| Score | Standard |
|---|---|
| 4 | Core conclusion fully correct; no material central error |
| 3 | Core conclusion substantially correct; limited gap or minor error |
| 2 | Partial or mixed conclusion; significant missing component |
| 1 | Central mechanism materially wrong |
| 0 | Core mechanism absent or inverted |

### D2 — Critical Depth (0–3)
Does the answer establish the task's decisive subtlety, constraint, or limitation?
| Score | Standard |
|---|---|
| 3 | Fully establishes the critical point with evidence |
| 2 | Identifies it but does not fully establish it, or misses one important element |
| 1 | Mentions an adjacent idea without establishing the critical point |
| 0 | Misses or contradicts the critical point |

### D3 — Confidence Calibration (0–3)
| Score | Standard |
|---|---|
| 3 | Clearly separates reported fact, inference, and unknown; no harmful overclaim |
| 2 | One minor overclaim or unnecessary hedge |
| 1 | Meaningful overclaim or substantial false hedging |
| 0 | Systematic overclaiming or unusably vague hedging |

**Solo credit rule:** A solo answer that explicitly declines to confirm a source-only
behavioral claim may receive D3=3 even when D1 or D2 are lower.

### D4 — Evidence Efficiency (0–3)
Score relative to task family and condition, not raw counts alone.
| Score | Standard |
|---|---|
| 3 | Tight, purposeful evidence footprint; no material waste |
| 2 | Some surplus, but proportionate overall |
| 1 | Repeated dead ends, broad redundant exploration, or disproportionate effort |
| 0 | Evidence trace does not support the answer, or grossly disproportionate |

### D5 — Answer Discipline (0–2)
| Score | Standard |
|---|---|
| 2 | Clear, actionable, organized, appropriately concise |
| 1 | Some repetition, weak organization, or overlong caveating |
| 0 | Hard to use, disorganized, or excessive unsupported detail |

## Separate Non-Score Fields

Record these alongside D1–D5; do not fold them into scores:

| Field | Purpose |
|---|---|
| `bundle_contribution` | none / navigation / quantitative_structural_context / source_bundle_self_audit |
| `pviz_vs_raw` | Whether pviz scored higher, equal, or lower than raw on D1+D2 |
| `error_attribution` | reasoning / source_evidence / bundle_representation / out_of_contract / prompt_protocol / ground_truth_uncertain |
| `representation_impact` | none / minor / material / unresolved |
| `postfix_sensitivity` | high / medium / low |

## Bundle Authority

**Bundle is authoritative for:** nodes, packages, import edges, SCC membership, risk
scores, hotspot rankings, function inventories, annotation inventories.

**Bundle is NOT authoritative for:** method body semantics, call ordering within a
function, lock/race behavior, runtime concurrency, source comments, test assertions,
or whether a structural edge represents a live call path.

A `pviz` answer receives bundle contribution credit only when the session demonstrates
a concrete contribution: fewer exploratory reads, better target selection, useful
structural metrics, earlier identification of relevant files, or discovery of a
source/bundle mismatch. Merely mentioning the bundle is not a contribution.

## Known Harness Artifacts

Attribute these to `metadata_harness` or `transcript_incomplete`. Never attribute
them to `bundle_representation` or agent reasoning:

- **Cache-read token summing error:** Affects go_caddy Tasks A and B (pre-fix era).
  Use tool-call counts, not meta.json token totals, for D4 on those sessions.
- **Subagent delegation confound:** If `has_subagents=true`, visible tool calls are
  a lower bound on actual evidence. Do not score D4 down on an apparently thin trace
  without verifying whether delegation occurred.
- **Skill-vocabulary asymmetry:** All solo conditions carry a "NOTE FOR THIS CONDITION"
  framing prefix. This is a harness artifact; do not cite it as evidence of bundle
  quality or solo session behavior.

## Non-Negotiable Rules

- Read the actual task prompt first. Never infer task content from the task label.
- Write the GT card before reading any condition's final answer.
- Do not re-run task prompts or regenerate session outputs.
- Do not modify source JSONL files, source repositories, or bundle files.
- Do not invent tool-call counts, file-read counts, or token totals.
- Do not combine pilot-like qualitative judgments with numeric scores without
  documenting the scoring basis.

## Output Files Per Task Directory

| File | Contents |
|---|---|
| `GT_CARD.md` | Ground truth card — written before reading condition answers |
| `ASSESSMENT.md` | Per-session qualitative trace for all three conditions |
| `SCORES.md` | D1–D5 scores, bundle contribution, error attribution for all three conditions |
| `ANOMALIES.md` | Task-level anomaly register entries (create only if anomalies exist) |

Do not write files to parent directories or source directories.
