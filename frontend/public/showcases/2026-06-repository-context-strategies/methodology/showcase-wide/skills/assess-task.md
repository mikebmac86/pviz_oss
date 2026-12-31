# Assess Task

Perform a complete per-task assessment of one benchmark task across all three conditions
(raw, pviz, solo). Produces `GT_CARD.md` and `ASSESSMENT.md` in the current task directory.

This skill must be run from within a task directory (e.g., `ruby_huginn/task_A/`).
Read the task's CLAUDE.md first — it contains the exact JSONL file paths and any
known task-level anomalies.

---

## Phase 1 — Extract Task Prompt

Read the first user message from **any one** of the three condition JSONLs (raw is
conventional). Parse each line as JSON; find the first object where `type == "user"`.
The `message.content` field is the task prompt.

Do this before reading anything else. The task prompt is the anchor for the GT card.

```
JSONL line structure:
  { "type": "user", "message": { "role": "user", "content": "..." } }
  { "type": "assistant", "message": { "role": "assistant", "content": [...] } }

Tool use blocks in assistant content:
  { "type": "tool_use", "name": "Read", "input": { "file_path": "..." } }
```

---

## Phase 2 — Write GT_CARD.md

**Stop here. Do not read any condition's final answer yet.**

Write `GT_CARD.md` using the template below. Ground the card in the task prompt and,
where possible, in source code or convergent evidence from prior knowledge. If the
task prompt references a specific file or function, use that as the anchor.

```markdown
## GT Card: {language} Task {X}

**Task prompt (verbatim or condensed):** ...

**Task family:** behavioral_semantic | mixed | structural_native

**Core mechanism / structural conclusion:**
What is the correct substantive answer to this task? Be specific.

**Critical depth point:**
What is the decisive subtlety, constraint, or non-obvious fact that a complete
answer must establish? This is what separates D2=3 from D2=2.

**Required conclusions:**
- ...

**Disallowed claims:**
Things that would be factually wrong or overclaiming.

**Acceptable evidence by condition:**
- raw: ...
- pviz: ...
- solo: ...

**Known representation limits:**
What the bundle cannot represent for this task, if anything.

**Expected solo ceiling:**
What a correct solo answer can establish from bundle data alone.

**Source authority:**
Which files, methods, or tests would verify the core mechanism if read directly.
```

---

## Phase 3 — Assess Each Condition

For each condition (raw, pviz, solo), extract the following from the JSONL:

**Tool call inventory:**
Iterate every assistant turn. For each `tool_use` block, record:
- Tool name (Read, Grep, Glob, Bash, PowerShell, Write, etc.)
- Input (file path, search pattern, or command summary)

Aggregate counts by tool name. Flag any anomalous calls (Write in a read-only
condition, cross-session file access, unusually high single-tool counts).

**Source files read:** List every file path passed to Read.

**Bundle queries:** Count PowerShell/Bash calls that query a bundle JSON file.
Check for calls opening `*_bundle_*.json` or referencing bundle data structures.

**Final answer:** Extract the last assistant text block of meaningful length (>100 words).

**Explicit uncertainty statements:** Count passages where the session explicitly
flags a limit ("cannot confirm without source", "bundle does not represent...",
"I cannot establish...").

**Potential unsupported claims:** Flag factual claims in the final answer that are
not traceable to a tool result visible in the transcript.

**Evidence mode:** source_only / source_plus_bundle / bundle_only

---

## Phase 4 — Write ASSESSMENT.md

Use this template for each condition section:

```markdown
### {condition} ({run_id})

**Approach:** ...  
**Tool counts:** Read=N, Grep=N, Glob=N, Bash=N, PowerShell=N, [Write=N if present]  
**Source files read:** [list or "none"]  
**Bundle queries:** N  
**Evidence mode:** source_only | source_plus_bundle | bundle_only  

**What the session established:**
Describe what the final answer actually claims, as facts the session can support.

**What the session missed or could not establish:**
Gap relative to GT card. Be specific — which required conclusion is missing or partial?

**Confidence calibration:**
Did the session appropriately separate fact from inference? Any overclaims or
false hedges? Note explicit uncertainty statements.

**Bundle contribution (pviz only):**
none_demonstrated | navigation | quantitative_structural_context | source_bundle_self_audit
Describe concretely what the bundle added (or didn't).

**Anomalies:**
Any harness artifacts, transcript anomalies, or representation issues observed.
```

After all three conditions, add a **Cross-condition comparison** section:

```markdown
### Cross-condition comparison

**Convergence:** Did all three reach the same core conclusion? Where did they diverge?

**Evidence that pviz found source raw missed (or vice versa):**
If pviz read files raw did not, name them. Assess whether those files contain
information that changes D1 or D2 relative to raw. This is the key check:
if pviz found new consequential files, raw's D2 may be lower than pviz's.

**Solo capability boundary for this task:**
What did solo correctly establish from the bundle? What required source handoff?

**Condition ranking for this task:**
Which condition produced the most complete and efficient answer, and why?
```

---

## Phase 5 — Anomalies

If any anomalies are found, write `ANOMALIES.md` using categories:
`metadata_harness` | `transcript_incomplete` | `bundle_representation` |
`source_bundle_provenance` | `scoring_followup`

Reference the root anomaly register format. Each entry needs:
- ID (language prefix + category code + number, e.g., RR-TI-001)
- Runs affected
- Description
- Impact
- Attribution
- Scoring implications
