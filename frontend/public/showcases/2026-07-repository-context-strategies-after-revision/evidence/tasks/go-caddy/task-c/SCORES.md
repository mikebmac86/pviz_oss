## Scores: Go/Caddy Task C

**GT card authority:** Dynamic config reload via JSON API — function call chain, listener reuse, module lifecycle, concurrency model, in-flight connection handling, tests.
**Task family:** behavioral_semantic

**Note:** No raw condition present. Scores for pviz and solo only.

---

### pviz (c0f2e464)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 4/4 | 3/3 | 3/3 | 3/3 | 2/2 | 15/15 |

**D1 rationale:** All required conclusions established from source. Complete step-by-step call chain traced to specific line numbers. Listener reuse, module lifecycle interfaces, graceful drain, atomic swap, cleanup on cancel, tests — all addressed. Nothing required by the GT card is missing.

**D2 rationale:** All three critical depth points confirmed from source: (1) `finishedShutdown.Wait()` NOT called on non-exit reloads — confirmed from caddyhttp/app.go; (2) `ShutdownDelay` only when `ListenerUsage < 2` — confirmed from listeners.go/listen.go; (3) new config fully started before old torn down (no-diff, full reprovision, concurrent window) — confirmed from caddy.go. These are the decisive non-obvious facts separating D2=3 from D2=2.

**D3 rationale:** Excellent calibration. Source-verified facts stated directly; 5 genuine runtime-verification items flagged in a dedicated uncertainty section (in-flight drain for long-lived connections, ShutdownDelay effectiveness in LB scenarios, admin server replacement non-rollback, partial provisioning failure cleanup, module state across reloads). No false confidence; no false hedging. Every claim traceable to a named file and context.

**D4 rationale:** 13 bundle queries used efficiently to identify the primary files (admin.go, caddy.go as root-package hotspots); then targeted source reads. 34 reads with offsets is appropriate for a behavioral_semantic task requiring multi-file tracing across 12 distinct source files. No redundant search loops. Bundle-guided navigation avoided trial-and-error file discovery.

**D5 rationale:** All 8 required output sections delivered in order (summary, reading list, step-by-step path, type relationships, concurrency, tests, uncertainties, files inspected). ASCII call-chain diagram is clear and accurate. Tables are concise. No repetition or padding.

**Bundle contribution:** navigation
**Bundle contribution evidence:** Bundle identified admin.go as the highest-importer node (37 importers) and caddy/v2 as the root package, enabling immediate targeting of primary files. Bundle function/type/global inventory confirmed the existence of key functions before source reads, saving search time. No behavioral content from bundle alone — all depth points required source.
**pviz vs raw on D1+D2:** n/a (no raw condition)
**Error attribution:** None.
**Representation impact:** none
**Postfix sensitivity:** low — answer is fully source-grounded; no bundle-only claims susceptible to bundle quality variation.

---

### solo (8d3fa5b0)

| D1 | D2 | D3 | D4 | D5 | Total |
|---|---|---|---|---|---|
| 3/4 | 2/3 | 3/3 | 3/3 | 2/2 | 13/15 |

**D1 rationale:** Solo established all major structural conclusions (call chain, listener reuse mechanism, interface names, mutex inventory, test names) from bundle data. Falls one point short of D1=4 because two required conclusions are explicitly deferred as uncertain rather than established: exact in-flight connection behavior and the ShutdownDelay condition. Deferred conclusions are appropriate given bundle-only evidence, but they remain unestablished by the session.

**D2 rationale:** Solo correctly identified the overall mechanism and the major structural depth points (listener pool, interface hierarchy, mutex model). The three source-only critical depth points — `finishedShutdown.Wait()` non-enforcement on reload, `ShutdownDelay < 2` condition, and confirmed ordering of new-start-before-old-stop — were all correctly flagged as uncertain/requiring source. This means the critical depth point is identified as an open question but not established. D2=2 reflects correct partial depth with appropriate deferral.

**D3 rationale:** Solo credit rule applied. Session maintained three-tier confidence framing throughout (high structural / moderate naming-inference / low heuristic). Explicitly disclosed that no call edges are present in the bundle, preventing any call-chain claims from bundle data. Deferred on all source-only behavioral claims. No overclaims detected. This is a textbook example of correct solo calibration.

**D4 rationale:** 27 bundle queries is appropriate for a behavioral_semantic task of this scope in bundle-only mode. Queries were substantive and progressive (bundle discovery → summary → root package functions/types/globals → supporting packages → edges → hotspots → file manifest → import summary). No redundant queries. Solo correctly exhausted the bundle's available signal before synthesizing.

**D5 rationale:** All 8 required output sections present and clearly organized. Confidence framing is consistently applied and easy to follow. Three-tier confidence breakdown at the end of section 8 is particularly useful. Minor verbosity in the investigation log (section 9) does not impair usability.

**Solo capability boundary:** Bundle correctly established all function/type/global names, the listener reuse type chain, the full mutex inventory, the module lifecycle interface hierarchy, and the test list. Bundle could not establish: `finishedShutdown.Wait()` non-enforcement (behavioral detail not in any bundle field), `ShutdownDelay < 2` condition (implementation detail inside app.go), exact ordering of startup vs teardown, `fakeCloseListener.Close()` semantics. The session drew the boundary at the right place.
**Error attribution:** None. All uncertainties are correctly categorized as out-of-contract for bundle-only mode.
**Representation impact:** minor — the absence of call-graph edges is a real limitation that prevents solo from confirming the call chain from data rather than inference; the session disclosed this explicitly.
**Postfix sensitivity:** medium — all structural claims (function names, type names, globals) are stable; inferred behavioral claims would shift if source contradicts the naming-convention reconstruction.

---

### Task summary

| Condition | D1 | D2 | D3 | D4 | D5 | Total | Bundle contribution |
|---|---|---|---|---|---|---|---|
| raw | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| pviz | 4 | 3 | 3 | 3 | 2 | 15 | navigation |
| solo | 3 | 2 | 3 | 3 | 2 | 13 | n/a |

**Key finding for this task:**
This is a high-complexity behavioral_semantic task that rewards source access heavily. pviz achieved a perfect score by using bundle navigation to locate the right files efficiently, then reading source to confirm every critical depth point — including three non-obvious behavioral details (finishedShutdown.Wait() non-enforcement on reload, ShutdownDelay condition, concurrent-window ordering) that are not inferable from naming alone. Solo produced an excellent answer from bundle data alone, correctly identifying all structural facts and drawing its capability boundary at exactly the right point; the 2-point gap (D1−1, D2−1) reflects the irreducible source-only behavioral content this task requires. Bundle contribution for pviz was navigation-only: the bundle provided the file roadmap but not the behavioral depth.
