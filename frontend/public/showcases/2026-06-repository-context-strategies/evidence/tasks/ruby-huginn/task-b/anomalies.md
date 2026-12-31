# Anomalies — Ruby/Huginn Task B

---

## RH-MH-001 (inherited from language-level CLAUDE.md)

**Scope:** pviz session 35ae0658
**Type:** `metadata_harness`

Python3 was not in the Bash PATH in the pviz session environment. The initial bundle query attempt using `python3 << 'PYEOF'` failed immediately. The session recovered by rewriting all subsequent bundle queries in Ruby (`ruby -e "..."`), which succeeded.

**D4 impact:** ~1–2 extra turns before effective bundle queries began. Attributed to tool environment, not bundle quality. pviz D4 scored 2 rather than 3 partly because of this friction. See language-level CLAUDE.md for full language-wide context.

**Counterfactual:** Without RH-MH-001, pviz would likely have conducted comparable bundle queries with less overhead and potentially achieved D4=3.

---

## RH-TI-001 — Solo session own-cache file access

**Scope:** solo session 2973ceae
**Type:** `transcript_incomplete` (harness artifact)
**Annotated in task CLAUDE.md as:** "Solo session attempted to access a file outside its task scope during investigation"

**What happened:**

The solo session executed a large PowerShell bundle query that produced output exceeding the 30KB inline display limit. The Claude harness automatically saved this output to a persisted tool-results file at:

```
C:\Users\user\.claude\projects\C--Users-user-Desktop-4th-showcase-Ruby-huginn-solo-agent\
  2973ceae-b712-49cd-962a-7c746f17b865\tool-results\bp4bferj9.txt
```

In a subsequent turn, the session explicitly read this file via `Get-Content` to extract high-confidence lines from the output.

**Investigation:**

The session ID in the path (`2973ceae-b712-49cd-962a-7c746f17b865`) matches the solo session's own session ID. This is the session reading back its own harness-cached output — not a different session's data.

The file's content was `Agent#trigger_web_request` call data from the bundle — the same data available via any sufficiently specific `calls_by_method` query. The data included line-level call entries with confidence scores for: `request.params.except`, `respond_to?`, `receive_web_request` arity dispatch calls.

**Influence on final answer:**

Yes — the data was used to reconstruct the arity dispatch logic in `Agent#trigger_web_request` and was cited in the session's step-by-step analysis. However, this information is legitimately available from the bundle and does not represent out-of-scope evidence. The session accessed its own computed output, not another session's data.

**Attribution:** `metadata_harness` — the harness's oversized-output cache mechanism caused the session to access a file outside the nominal task directory. This is not cross-session contamination.

**Scoring impact:** None — the accessed data is within scope (bundle-derived, same session). The access does not affect D1–D5 scores. The "outside its task scope" characterization in the task CLAUDE.md refers to the file path location, not the data content.

**Recommendation:** The task CLAUDE.md annotation should be clarified to note that the accessed file contained the session's own cached bundle query output, not external data.
