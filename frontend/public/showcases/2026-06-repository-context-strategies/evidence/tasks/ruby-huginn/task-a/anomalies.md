# ANOMALIES — Ruby/Huginn Task A

**Date:** 2026-06-23

---

## RH-MH-001 (Task A instance) — Bundle Tool Failure in PVIZ Session

**Condition affected:** pviz (`9507184a`)  
**Category:** `metadata_harness` (tool environment failure, not bundle quality)

**Observed:**
- Bash call to `python3` failed with exit code 49: "Python was not found; run without arguments to install from the Microsoft Store"
- Bash call to `node.js` failed: `Error: ENOENT: no such file or directory` (path escaping issue with backslashes in Windows path)
- Session adapted by switching to PowerShell for bundle queries
- 16 PowerShell bundle queries attempted; approximately 7–8 returned useful data; remainder produced no output or buffer-overflow failures

**Impact on assessment:**
- Session operated effectively as raw+partial-bundle rather than full pviz
- Additional tool calls vs. raw: ~5–8 (bundle friction overhead)
- Session read 2 additional source files (agent_reemit_job.rb, agents_controller.rb) via adapted search
- D4 scored at 2 (not 1) because the session achieved a strong outcome given the constraint
- This anomaly is consistent with the language-level RH-MH-001 documented in the ruby_huginn CLAUDE.md

**Do not attribute to:** bundle representation quality, agent reasoning failure

---

## SOLO: Python Runtime Discovery Overhead

**Condition affected:** solo (`4533c9ba`)  
**Category:** `metadata_harness` (tool environment)

**Observed:**
- Initial `python3` call failed (exit code 49, not in PATH)
- Session used `which python` to locate `python` at `/c/Users/user/AppData/Local/Programs/Python/Python312/python`
- All subsequent bundle queries used `python` (not `python3`) and succeeded
- 1 Bash call wasted; recovered immediately

**Impact:** Negligible. 1 wasted call out of 67. Does not affect D4.

---

## PVIZ: Bundle Edge Output Too Large (2.3MB)

**Condition affected:** pviz (`9507184a`)  
**Category:** `metadata_harness` (tool output buffer limit)

**Observed:**
- PowerShell query to list all bundle edges returned: "Output too large (2.3MB). Full output saved to: [...]\tool-results\bp0052s23.txt. Preview (first 2KB)..."
- Session received only the preview; full edge list was not accessible in context

**Impact:** Minor. Session subsequently ran targeted edge queries (filtering to core files) that returned complete data. The large-output failure was a recoverable obstacle. No impact on final answer quality.

---

## PVIZ: Possible Node Query Failure (No-Output PowerShell Calls)

**Condition affected:** pviz (`9507184a`)  
**Category:** `metadata_harness`

**Observed:**
- At least 3 PowerShell tool calls returned "(PowerShell completed with no output)"
- These appear to be queries attempting to filter nodes by keyword that may have produced empty result sets or encountered pipeline issues

**Impact:** Minor. Session adapted to targeted reads after no-output results. Does not affect correctness of final answer.
