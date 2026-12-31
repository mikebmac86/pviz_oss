# Anomalies — Go / Caddy Task B

## GC-MH-001 — Pre-fix harness era (cache-read token summing error)

**Type:** `metadata_harness`
**Severity:** Affects D4 scoring basis only; does not affect answer quality scores.

**Description:**
go_caddy Task B sessions were captured in the pre-fix era of the harness, before the
cache-read token summing error was corrected. Meta.json token totals for all three
conditions (raw, pviz, solo) may be distorted and are not reliable for efficiency
comparisons.

**Applied mitigation:**
D4 scores are based exclusively on tool-call counts extracted from the JSONL transcript:
- raw: 24 tool calls
- pviz: 38 tool calls
- solo: 54 tool calls

Meta.json cost and token totals were not consulted for D4 scoring.

**Attribution:** Known harness bug (pre-fix era). Not attributed to bundle representation
or agent reasoning.

**Reference:** GC-MH-001 documented in go_caddy language-level CLAUDE.md and task_B CLAUDE.md.
