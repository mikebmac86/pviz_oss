# Anomalies — Go / Caddy Task A

## GC-MH-001 — Pre-fix harness era (cache-read token summing error)

**Type:** metadata_harness
**Affects:** raw (23ab8ea5), pviz (d57efde9), solo (497eac55)
**Severity:** Low (D4 unaffected; tool-call counts used instead)

Meta.json cost and token totals for all three Task A sessions may be distorted by
the pre-fix cache-read summing error documented in the language-level CLAUDE.md.
Raw meta.json reports: raw=$1.06, pviz=$1.32, solo=$1.54.
These figures were **not used** for D4 scoring. Tool-call counts from JSONL transcripts
(raw=29, pviz=31, solo=49) were used exclusively.

**Attribution:** metadata_harness. Does not affect bundle_representation or agent
reasoning scores.

---

## GC-MH-002 — pviz meta.json records task="1" (should be "A")

**Type:** metadata_harness
**Affects:** pviz (d57efde9) meta.json only
**Severity:** Negligible (no scoring impact)

The file `go_caddy_pviz_taskA_run1_d57efde9.meta.json` records `"task": "1"` rather
than `"task": "A"`. Filename `go_caddy_pviz_taskA_run1_d57efde9.jsonl` is canonical.
Session content confirmed: first user message is the Task A prompt ("Trace an HTTP
Request Through Caddy's Module System"); cwd is `caddy-pviz-agent`; all source reads
are within the Caddy repository. No ambiguity about session identity.

**Attribution:** metadata_harness. No impact on assessment or scoring.

---

## PVIZ-001 — Bundle schema probe failure (KeyError: indexes)

**Type:** transcript_incomplete (minor investigation artifact)
**Affects:** pviz (d57efde9), tool calls #4–6
**Severity:** Negligible (3 tool calls, no scoring impact beyond minor D4 note)

Three consecutive attempts to read the bundle schema hit `KeyError: 'indexes'`
(bundle v1.2 does not have an `indexes` top-level key). Each attempt recovered
partial data: schema_version and languages were obtained by tool call #5.
The agent did not persist with repeated identical attempts after confirming the
key does not exist (tool #7 moved to a different query strategy). The 3 probes are
a minor inefficiency, noted in the D4 rationale for pviz but not material to the
score outcome.

**Attribution:** Not a bundle_representation defect. The query script assumed a schema
key that does not exist in this bundle version. Harness/protocol artifact.
