# Anomalies — TypeScript / Vite Task C

---

## TV-MH-001 — pviz_taskC meta.json records task=A

**Anomaly ID:** TV-MH-001 (pre-existing; documented in typescript_vite/CLAUDE.md)
**File affected:** `typescript_vite_pviz_taskC_run1_0e906c68.jsonl`
**Type:** metadata_harness

**Description:**
The `.meta.json` file for the pviz Task C session records `task=A`. The filename `typescript_vite_pviz_taskC_run1_0e906c68.jsonl` is canonical per CLAUDE.md. The session content was verified to be a Task C investigation (first user message is the HMR pipeline trace prompt, matching the raw and solo Task C sessions).

**Verification:**
Session content confirmed by comparing the first user message UUID and content across conditions:
- raw: `ce7a5bf2-892d-4a37-8a73-d452178ec055` → Task C prompt ✓
- pviz: task prompt extracted from first user turn → identical Task C HMR prompt ✓
- solo: same Task C HMR prompt ✓

**Impact on scoring:** None. The session content is unambiguously Task C. The meta.json field error is a harness artifact and does not affect the tool call trace, source reads, bundle queries, or final answer.

**Attribution:** metadata_harness — not a bundle representation issue, not an agent reasoning error.

---

## TV-OBS-001 — Solo condition: 67 bundle queries for behavioral_semantic task

**Anomaly ID:** TV-OBS-001 (new, task-level)
**File affected:** `typescript_vite_solo_taskC_run1_6c5803f4.jsonl`
**Type:** transcript_incomplete (evidence-footprint observation)

**Description:**
The solo session used 67 tool calls, all querying the bundle via PowerShell Node.js scripts. This is substantially more than the raw (26) and pviz (29) conditions. Several specific redundancies were identified:
- python3 bundle inspection attempt (likely failed, replaced by Node.js) — 1 wasted call
- Edge field format discovery: 3 queries to discover `src`/`dst` field names (same issue as pviz encountered)
- Multiple marginal queries: `discovery_manifest`, `api_surface` type-check (2 queries), `SCC` membership, `cycles` summary, `clientInjections`, `baseEnvironment`, `invokeMethods`, `serverModuleRunner`, `runnableEnvironment` — most yielded marginal new content

**Impact on scoring:** Affects D4 (scored 1/3). The 67-call footprint is disproportionate for the information gained, even accounting for the solo condition's bundle-only constraint and the behavioral_semantic task complexity.

**Attribution:** D4 scoring applies this; no harness artifact involved. This is an agent behavior observation, not a harness or bundle issue.

---

## Summary

| ID | Type | Condition | Impact |
|---|---|---|---|
| TV-MH-001 | metadata_harness | pviz | None on scoring; use filename for task identification |
| TV-OBS-001 | transcript_observation | solo | D4=1/3 (disproportionate evidence footprint) |
