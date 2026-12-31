# Visual baseline policy

Every screenshot set belongs to exactly one class. The class is recorded in the set's `SET.json` (`class`, `source`, `revision`, `captured_at`, `approved_by`).

| Class | Meaning | Who creates it | Can be a comparison target? |
|---|---|---|---|
| **current** | How a given revision renders today, e.g. `P1-baseline/current` (ZIP frontend, commit `1cece2c`) | harness | Yes, for **before/after** within a work package (detecting what changed) |
| **historical** | Earlier revisions or archived sites (Wayback, `ae96c66` candidate, RC `08823e7d`, production captures) | harness | Reference only; never an automatic target |
| **approved** | The design the owner has signed off, per page and viewport | **owner only** (`APPROVAL.md` with name and date) | Yes. This is the target for `vs-reference` comparisons and, once present, the blocking CI comparison |
| **proposed** | An intentional redesign in a work package, before approval | developer, with `DESIGN_CHANGES.md` | No, until approved |
| **regression** | An unintended difference found in before/after or vs-approved | reviewer, in `findings.md` | n/a; it must be fixed or reclassified by the owner |

**Rules**
1. Current-state captures are **never** approved automatically, including P1 and production.
2. Pixel metrics are triage aids. Every diff above 0.5 % of pixels, every height change, and every technical flag is classified by a human as INTENDED (linked to `DESIGN_CHANGES.md`), REGRESSION, or NOISE.
3. Technical rendering failures (navigation, page or hydration errors, missing assets, broken links, horizontal overflow, failed scripted states) are gated separately by `technical_gate.py`, whatever the design state.
4. A frontend work package is complete only with these files: `before/`, `after/`, `diff/`, `findings.md`, the technical-gate output, and the owner's `APPROVAL.md`.
