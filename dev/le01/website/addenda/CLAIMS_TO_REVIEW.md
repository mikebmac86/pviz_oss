# Addenda refresh: claims handling

Every number in the four addenda is computed from the current-analyzer runs, from the retired analyzer's
historical October 2026 run, from the AST import truth, or is quoted from the original showcase. Each data-dependent
statement goes through `common.claim()`. A guarded statement either switches to a computed alternative wording or,
if no alternative is written, **stops the build** with `claim '<id>' no longer holds`. The decision for every claim
is recorded in `demo-refresh/addenda-build.json` (`claims`); in replay mode all 41 claims resolve as in October.

## Claims that stop the build if they change (rewrite needed)

| Addendum | Claim |
|---|---|
| fastapi | When some versions are not exact: the only differences are the `fastapi/_compat` attribution defect, which the retired analyzer shares, and which merges the real cycles |
| fastapi | The retired analyzer's runtime figures equal its full figures (historical; always true) |
| scrapy | When current upstream is not exact: every difference involves an underscore-prefixed module or an `__init__.py` attribution |
| scrapy | Conclusion, when the starting point is not exact |
| context | Each row's base claim: Caddy call data; Micrometer back-references plus search classes in the cycle; kotlinx `implements` links; Huginn's 12-node cycle plus extra `receive!` callers; Vite with no type-only marking and at most 3 caller files into `config.ts`, or (partly closed) both `defineConfig` and `resolveConfig` resolved from at least 2 caller files each (rewritten 2026-12-02: `defineConfig` became the most-called export, 117 playground configs, so the page names both) |
| context | The gap-status vector equals October's. The diff, conclusion and summary prose list the closed and open gaps, so any status change (for example Textual becoming Closed, or ripgrep resolved) stops the build until that prose is rewritten |
| context | All 7 languages have call data |
| vscode | Same cycle groups, largest groups and `lifecycle.ts` top hub as the retired analyzer |
| vscode | The largest group lies in chat/notebook/terminal; Electron, clap and Tokio are detected exactly |
| vscode | Ambiguous-only detections are mostly Copilot fixtures; the blast radius hits the 500-node cap |
| vscode | Every resolved caller into `processes.ts` is an importer; the repository exceeds the largest hosted SLOC cap |

## Claims with computed alternative wording

| Addendum | Alternatives |
|---|---|
| fastapi | Exact in all versions vs N of M (paragraph, conclusion, summary, hero); `applications.py` imported only via `__init__`; TYPE_CHECKING split absent or present (adds a runtime row); busiest call pairs; routes in docs (share) |
| scrapy | Starting point exact or not; TYPE_CHECKING split; current upstream exact; summary and hero |
| context | kotlinx structural flag (Partly closed or Closed); Textual runtime split (Partly closed or Closed); ripgrep Open or Closed. Note that every status change also trips the status-vector guard above |
| vscode | Over an hour vs N minutes; bundle "much larger" (at least 2× the retired analyzer's compressed size); conclusion cost phrase |

## Not data-driven: review by hand on the real refresh

1. **fastapi**, "Within-file growth … not contradicted" and "routing.py remains a large, central module". These are qualitative and not recomputed; line counts come from the original.
2. **fastapi section 8 / scrapy / Textual AST figures.** These come from the October AST truth files: the same commits, and independent of the analyzer. `py_import_truth.py` is included if you want to recompute them from the clones.
3. **context.** The GT-card quotes (importers 95, card SCC 12, 3 missed ripgrep importers) and "scores unchanged" are historical. The Huginn callers were "checked in the source" in October; the builder now checks that the call graph lists them.
4. **vscode.**
   - "The additional TypeScript relations (constructions, extends, implements) do not change them". Only the outcome (same structure) is asserted.
   - Processes facts use structural importers (any kind). The October definition gave 19; confirm the real-mode number is comparable.
   - The cap sentence is new. It reads `max_sloc` and the largest `LANGUAGE_CAP_DEFAULTS` from `backend/services/usage_policy.py`: 150,000 by default, at most 500,000. If Policy E language caps stay disabled in production, consider dropping "at most … under the per-language limits".
   - The current bundle sizes come from the run files, the retired analyzer's from the October published table (`october-published-sizes.json`).
5. **Wording.** Every callout says "First published in October 2026; refreshed on <date> with the current analyzer". No page claims the analyzer is what hosted analyses use.

**2026-11-02:** the Scrapy addendum was withdrawn at the owner's request. Its rows above are historical and are no longer checked or published.
