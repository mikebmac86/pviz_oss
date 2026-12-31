# Anomaly Register — go/caddy Task C

---

## GC-TC-001 — Raw session: 13 tool calls (lowest raw count in go_caddy)

**Type:** transcript_quality  
**Condition:** raw (`516f52c9`)  
**Severity:** low (resolved)

**Description:** The raw Task C session used only 13 tool calls — flagged in task CLAUDE.md as the lowest raw count for any go_caddy session. Assessment confirms this is **high efficiency, not scope narrowing**. The session read 9 source files, answered all 8 requested output items, and cited line numbers throughout.

**Resolution:** No scoring adjustment warranted. D4 scored at 3/3 (tight, purposeful footprint). The sequential read strategy (Glob → core files → Grep for listener types → targeted `listen.go` read) was optimally suited to this behavioral-semantic task.

---

## GC-TC-002 — Solo session: environmental tool failures at session start

**Type:** transcript_incomplete (harness/environment artifact)  
**Condition:** solo (`008a269b`)  
**Severity:** low

**Description:** The first 4–5 tool calls in the solo session were environmental failures:
- `python3` not found in the agent's PATH
- `python` invoked without `encoding='utf-8'` parameter, causing a read failure
- Retry with encoding parameter succeeded

These failures account for ~5 of the 61 total tool calls but inflated the apparent overhead. The underlying investigative efficiency (after the setup phase) was ~56 effective bundle queries.

**Attribution:** `metadata_harness` — the Python interpreter environment was inconsistent between sessions. Not attributable to bundle representation or agent reasoning.

**Scoring note:** D4 for solo was scored at 1/3 based on the total call count and redundant mid-session re-querying, not primarily due to these environmental failures. Even excluding setup failures, ~56 bundle queries for the structural answer achieved is disproportionate.

---

## GC-TC-003 — Solo: `lastConfigMatches` function name error

**Type:** minor_factual_error  
**Condition:** solo (`008a269b`)  
**Severity:** low

**Description:** The solo session identified the same-config short-circuit as calling a function named `lastConfigMatches`. Source-grounded sessions (raw and pviz) confirm the actual mechanism in `changeConfig` is an inline `bytes.Equal(rawCfgJSON, newCfg)` comparison (caddy.go:220), not a separately named function. The bundle's `lastConfig*` globals (`lastConfigFile`, `lastConfigAdapter`, `lastConfigMu`, `getLastConfig`, `SetLastConfig`, `ClearLastConfigIfDifferent`) relate to the autosave/CLI reload path, not the `changeConfig` same-config guard.

**Attribution:** `source_evidence` — the error arises from bundle-only investigation; the bundle's global and function inventories include both the `changeConfig` inline path and the `lastConfig*` autosave path without allowing the session to distinguish which belongs to which call site.

**Scoring impact:** Contributed to D1=3 (limited gap); does not affect D3 (the solo explicitly labeled the claim with bundle source and did not overclaim certainty about the mechanism).
