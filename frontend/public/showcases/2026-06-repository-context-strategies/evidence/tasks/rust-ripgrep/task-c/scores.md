# Scores — rust/ripgrep Task C
# Trace Parallel Directory Traversal and Work Distribution

**Task family:** behavioral_semantic
**GT card:** GT_CARD.md (written before any condition answer was read)

---

## Scoring Rubric Reference

| Dimension | Max | What it measures |
|---|---|---|
| D1 Core Correctness | 4 | Central conclusion correct and complete |
| D2 Critical Depth | 3 | Decisive subtlety established with evidence |
| D3 Confidence Calibration | 3 | Fact / inference / unknown clearly separated |
| D4 Evidence Efficiency | 3 | Footprint proportionate to task + condition |
| D5 Answer Discipline | 2 | Clear, usable, organized, concise |

**Critical subtleties for this task (from GT card):**
- Workers ARE the searchers — no separate search pool (same threads do walk + search)
- crossbeam_deque LIFO work-stealing (not channel, not rayon, not breadth-first)
- BufferWriter::print() as output serialization (per-thread buffer, atomic flush)
- Thread count cap at min(available_parallelism, 12) — not unconstrained
- Sorting forces threads=1 (behavioral constraint)
- active_workers + quit_now termination protocol

---

## RAW

### D1 — Core Correctness: 4/4

All core conclusions fully correct. WalkParallel identified as the parallelism driver; workers confirmed as both walkers and searchers on the same threads; crossbeam_deque LIFO work-stealing described accurately; BufferWriter::print() as atomic per-file output flush; thread count formula (min(avail_par, 12)) sourced directly from hiargs.rs:168–174; termination via active_workers + quit_now with domino propagation; files_parallel mpsc contrast noted. No material central errors.

### D2 — Critical Depth: 3/3

All decisive subtleties established with source evidence:
- "traversal IS the dispatch" — explicitly stated and traced to Worker::run_one()
- LIFO depth-first rationale — quoted ("disastrous" for breadth-first at crates.io scale)
- BufferWriter.print() atomic flush — traced to main.rs:204
- Thread count cap at 12 — explicitly sourced (hiargs.rs:168–174 and walk.rs:1433–1439)
- Sorting forces threads=1 — noted with assertion at hiargs.rs:912
- active_workers + quit_now protocol — traced to walk.rs
- files_parallel mpsc contrast — correctly distinguished

### D3 — Confidence Calibration: 3/3

Clearly distinguishes source-verified claims from uncertainties. Explicitly flags: termcolor BufferWriter internals (external crate), steal batch size (crossbeam implementation detail), 1ms sleep latency effects, thread reuse (process-per-run caveat), SeqCst visibility. No harmful overclaims. All structural/behavioral claims are grounded in specific file:line citations.

### D4 — Evidence Efficiency: 3/3

Evidence footprint is tight and purposeful. Navigation overhead (6 directory listings) is minimal relative to the task complexity. Source reads were targeted — walk.rs read at specific offsets (1310, 1710, 1855, 600, 1225) covering precisely the concurrency sections without reading unrelated parts. Greps were targeted. One potentially unnecessary check (misc.rs for threads) was brief. No dead ends in the substantive investigation.

### D5 — Answer Discipline: 2/2

Structured around all 8 requested components. Implementation path is step-by-step, accurate, and actionable. Type relationship diagram is correct. Tables are clear. Not repetitive. Uncertainties section is bounded and specific, not vague caveating.

**RAW Total: 15/15**

---

## PVIZ

### D1 — Core Correctness: 4/4

Same accuracy as raw. All key claims correct: WalkParallel, workers=searchers, crossbeam LIFO, BufferWriter output coordination, thread count formula, active_workers + quit_now termination, files_parallel mpsc contrast, Stats Mutex in main.rs. One additional bundle-derived detail: crossbeam-deque version 0.8.3.

### D2 — Critical Depth: 3/3

Same depth as raw. All decisive subtleties established with source evidence (same sources read). Bundle contributed the 17-type inventory for walk.rs and node-level function lists for search.rs, but the actual critical-depth claims were confirmed by reading source.

### D3 — Confidence Calibration: 3/3

Same calibration as raw. Explicitly flags termcolor internals, steal batch size, BufferWriter Buffer Clone semantics, and Stats AddAssign as requiring verification. The "Bundle Queries Used" documentation section adds transparency about which claims come from bundle vs. source.

### D4 — Evidence Efficiency: 2/3

Some surplus in the walk.rs reads: pviz read walk.rs in sequential chunks (0–200, 200–600, 600–1000, 1000–1500, 1500–1900 = ~1900 lines total) when the concurrency-relevant sections are concentrated around lines 1300–1890. Raw was more surgical, using targeted offsets. The bundle node metadata for walk.rs listed the types but did not narrow down which sections to read — so pviz still read broadly. Bundle provided navigation efficiency but not read-targeting efficiency.

### D5 — Answer Discipline: 2/2

Structured, clear, accurate. The bundle query documentation section is transparent. Slightly longer than raw due to bundle query log, but not repetitive or disorganized.

**PVIZ Total: 14/15**

### Bundle Contribution: navigation

The bundle node list (101 paths) enabled rapid file identification before any source read. Node metadata confirmed type inventories for key files. Crossbeam-deque version confirmed from Cargo.toml via bundle query. However, the bundle did not enable more targeted source reads than raw achieved — pviz read walk.rs less efficiently than raw despite having bundle guidance. Bundle contribution is real but modest (navigation only, not read-targeting or source_bundle_self_audit).

### pviz_vs_raw: equal (D1+D2: pviz=7, raw=7)

---

## SOLO

### D1 — Core Correctness: 3/4

Core architecture correct: WalkParallel, crossbeam_deque work-stealing, no rayon, no mpsc (all confirmed by import scan). Workers-as-searchers correctly inferred from docstring evidence. However:
- **Thread count default formula** cannot be confirmed from bundle (hedged appropriately as unknown)
- **Mutex claim error**: Solo states "The only Mutex in the entire concurrency layer lives in walk.rs" — incorrect. `main.rs` uses `Mutex::new` inline for stats aggregation (no `use` declaration, so import scan missed it). The claim about the Mutex's purpose ("likely guards shared output stream") is also wrong — output coordination is via termcolor's BufferWriter, not a Mutex in walk.rs.
- Root path seeding described as "heuristic: likely thread 0" — incorrect (round-robin across all threads)

Central mechanism is right; one meaningful supplementary error on output coordination attribution.

### D2 — Critical Depth: 2/3

Correctly establishes:
- Walkers ARE searchers (from docstring evidence about `visitor.visit()`)
- LIFO depth-first rationale (from docstring: "stack instead of channel")
- Termination via active_workers (from globals)
- No-channel, no-rayon confirmation (from full import scan)

Does not establish:
- **Thread count cap at 12** — correctly called out as unavailable in bundle
- **BufferWriter mechanism** — inferred incorrectly (Mutex in walk.rs, not termcolor's BufferWriter)
- **files_parallel mpsc contrast** — solo identifies no mpsc anywhere, which is correct but the files_parallel mpsc channel is not visible to solo

Identifies the decisive structural point (workers=searchers) but the output coordination subtlety is misattributed.

### D3 — Confidence Calibration: 3/3

Excellent calibration throughout. Seven open questions explicitly listed. "Bundle-Only Limitations" table systematically documents what cannot be answered without source. Mutex claim hedged with "purpose not fully visible without source, likely..." (not asserted as fact). Thread count formula explicitly flagged as unknown. Root path seeding flagged as "heuristic; requires source verification." Solo credit rule applies — the answer correctly declines to confirm behavioral facts beyond what the bundle can support.

### D4 — Evidence Efficiency: 2/3

33 Bash Python queries for a behavioral_semantic task in solo condition. Some redundancy: multiple node queries returned overlapping type information; several queries covered the same node from different angles. However, for solo condition on a complex concurrency system, systematic multi-angle bundle interrogation is appropriate — no single bundle field gives the complete picture, so iterative narrowing is expected. The evidence gathered (imports, types, globals with docstrings, edges) was genuinely necessary and collectively built a coherent picture. Some surplus exists but overall proportionate to the task and condition.

### D5 — Answer Discipline: 2/2

Well-organized around all 8 requested sections. The "Bundle Queries Used" table and "Bundle-Only Limitations" table add transparency without padding. "Open Questions" section is specific and actionable. Not repetitive.

**SOLO Total: 12/15**

---

## Score Summary

| Dimension | raw | pviz | solo |
|---|---|---|---|
| D1 Core Correctness (0–4) | **4** | **4** | **3** |
| D2 Critical Depth (0–3) | **3** | **3** | **2** |
| D3 Confidence Calibration (0–3) | **3** | **3** | **3** |
| D4 Evidence Efficiency (0–3) | **3** | **2** | **2** |
| D5 Answer Discipline (0–2) | **2** | **2** | **2** |
| **Total (0–15)** | **15** | **14** | **12** |

---

## Non-Score Fields

### bundle_contribution
- raw: `none`
- pviz: `navigation` — node list enabled rapid file identification; type inventories confirmed walk.rs structure; crossbeam version from bundle Cargo.toml. Did not enable tighter source reads.
- solo: `quantitative_structural_context` — bundle provided the primary evidence base (type inventories, import scans, docstrings, edge maps). Without source, this is the only available evidence tier.

### pviz_vs_raw
`equal` — D1+D2: raw=7, pviz=7. Pviz scored 1 point lower on D4 due to less efficient walk.rs reads, but content quality was identical.

### error_attribution
- raw: n/a (no errors)
- pviz: n/a (no errors)
- solo: `bundle_representation` (primary) + `source_evidence` (secondary)
  - Mutex import scan missed `main.rs`'s inline `std::sync::Mutex::new` (no `use` declaration → not captured in import inventory) → bundle_representation gap
  - BufferWriter mechanism not representable from bundle (termcolor is external, its internals not in bundle) → source_evidence limitation
  - Thread count formula not in bundle → source_evidence limitation
  - Root path seeding heuristic error → reasoning (no bundle evidence for or against)

### representation_impact
- raw: `none`
- pviz: `none` (bundle aided navigation but no answer-content errors from bundle)
- solo: `minor` — the Mutex import gap led to a wrong output-coordination claim, but the claim was hedged appropriately. The thread count gap was correctly identified as unknown. Core conclusion not materially distorted.

### postfix_sensitivity
- raw: `low` — the task was well-defined, the concurrency mechanism is clearly bounded
- pviz: `low`
- solo: `medium` — task asks for source-grounded answer; solo cannot be source-grounded; the answer correctly acknowledges this but the thread count and output coordination conclusions would change significantly if source were available

---

## Anomalies
None identified for this task. See GT_CARD.md for the full scoring anchor list.
