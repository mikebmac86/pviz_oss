# Call-resolution accuracy

The engine classifies every call site as `RESOLVED_INTERNAL`, `EXTERNAL`, `AMBIGUOUS` or `UNRESOLVED`, and
every bundle reports the counts (`call_graph.summary.by_language`). Until this directory existed nothing
measured whether the answers are right. The engine suite checks behaviour on small fixtures; it cannot say
"92% of the edges PViz asserts in a real repository are correct".

## Method

1. **Corpus.** `corpus.json` pins one mid-size repository per language at a commit.
2. **Analyze** each one offline in the backend test image (`analyze_repo.py`).
3. **Sample** (`accuracy.py sample`): per language and status, the N lowest-ranked units, where a unit's rank is
   the sha256 of its identity. The sample is reproducible and independent of order, and a unit that stays in
   the population keeps its rank, so most labels survive an engine change (`accuracy.py merge`).
4. **Label** every sampled unit against the source (rules below). A label names its labeller.
5. **Score** (`accuracy.py score`): precision of resolved edges with a 95% Wilson interval, the share of
   EXTERNAL answers that are right, the share of UNRESOLVED / AMBIGUOUS sites that do have a static internal
   target, and a recall estimate that scales each stratum's sample to its population.

```bash
python tests/accuracy/accuracy.py sample OUT/click/bundle.json --per-stratum 50 \
    --repo pallets/click --commit <sha> --engine-version "$(cat OUT/click/engine_version.txt)" \
    -o tests/accuracy/sheets/click.jsonl
python tests/accuracy/accuracy.py score tests/accuracy/sheets/*.jsonl --json OUT/accuracy.json
python -m pytest tests/accuracy -q -p no:cacheprovider      # the tool's own tests (no Docker)
```

## Labelling rules

Open `caller_file` at `line`, find the call named `callee_name`, and decide what it calls **by reading the
source**, never by trusting `engine_target` or `reason`. Fill `verdict`, `labeller`, and `truth` where asked.

| Status | Verdict | Meaning |
|---|---|---|
| RESOLVED_INTERNAL | `correct` | The call can only reach `engine_target` (or, for a dynamic dispatch, `engine_target` is the declared target the code names) |
| | `wrong_internal` | It calls a different symbol of the repository. `truth` = `file#Symbol` |
| | `wrong_external` | It calls something outside the repository (stdlib, a dependency) |
| EXTERNAL | `correct` | The target is outside the repository |
| | `internal` | The target is a symbol of the repository: a missed edge. `truth` = `file#Symbol` |
| AMBIGUOUS, UNRESOLVED | `internal` | Reading the code gives exactly one repository symbol. `truth` = `file#Symbol` |
| | `external` | The target is outside the repository |
| | `dynamic` | No single static target: the receiver's type depends on run-time data, a callback parameter, reflection |
| any | `unknowable` | The labeller cannot decide from the source. Excluded from every score |

Conventions:

- A constructor call `Foo(...)` targets the class `file#Foo`.
- A method reached through inheritance targets the class that **defines** it.
- **Declared target (owner decision 2026-11-11).** A method called on a receiver whose declared type is a
  repository class, interface or trait targets the method as declared on that type (naming the type that
  defines or declares it), also when a subtype overrides it or the declaration is abstract. The engine marks such
  an edge as dispatch (`*_virtual_dispatch` / `*_dispatch` reasons, confidence 0.7) and lists the possible
  overrides. `dynamic` is for a receiver with no declared repository type: an untyped callback, run-time data.
- Kotlin expect / actual: the `expect` declaration and the platform `actual` of the same member are both the
  right target; only the wrong class, member or overload is `wrong_internal`.
- A function made by a factory (`const parse = _parse(Err)` where `_parse` returns a function it creates): the
  engine has no symbol for the returned closure and attributes the closure's own calls to the factory, so a call
  of `parse(..)` that names the factory (`_parse`) is `correct`. When the factory returns one named local function
  (`const fn = ..; return fn;`) the engine names that function (`_parse.fn`), which is also `correct`.
- A TypeScript interface that no class implements, whose methods are functions stored in the object literal of
  the same-named constant (`interface ZodType {..}` + `const ZodType = make(.., { check() {..}, parse: function
  _parse() {..} })`): the stored function is the target. The engine writes it `file#<object#N>.check` (N counts,
  in source order, the file's object literals that hold methods outside any named function) or, for a named
  function expression, by its own name (`file#_parse`). The interface's signature has no symbol of its own.
- A test file is part of the repository.
- `truth` uses the engine's symbol form (`path/to/file.py#Class.method`) so labels can be compared.

## The nightly gate

`.github/workflows/accuracy-corpus.yml` runs `run_corpus.py --baseline baseline_totals.json --digests
baseline_digests.json --determinism` every night. It fails when two analyses of one commit differ, when a result
digest (`bundle_digest.py`: nodes, file edges, resolved call edges, totals) differs from the accepted one, when a
language resolves fewer call sites, or when an analysis is not `complete`. It labels nothing.

An engine change that is meant to change results is accepted by re-running the corpus for the affected
repositories and committing the files it writes:

    python tests/accuracy/run_corpus.py --image IMAGE --work DIR --only zod,express --resample \
        --baseline tests/accuracy/baseline_totals.json --write-digests tests/accuracy/baseline_digests.json

then labelling the new units of the sheets and copying the new totals into `baseline_totals.json`.

## Candidate edges (finding M18)

A call on a receiver of unknown type stays UNRESOLVED. When the repository declares exactly one function or
method with the called name, the engine offers it as a **candidate** (`call_graph.candidate_edges`, basis
`unique_callable_name_in_repository`; `backend/pviz_engine/saas_analyzer/analyzer_store/candidate_edges.py`).
Candidates are not edges: they are in no resolved count, and the precision and recall figures above do not
include them. Their own precision is measured the same way, on their own sheets:

```bash
python3 tests/accuracy/candidates.py sample WORK/out/<name> --repo <name> --n 40 --out tests/accuracy/sheets/candidates/<name>.jsonl
python3 tests/accuracy/candidates.py score tests/accuracy/sheets/candidates/*.jsonl
```

A row is `correct` when the candidate declaration is what the call reaches at run time, `wrong` when something
else runs (typically a library object's method of the same name), `unknowable` when the source does not
decide. The result digest (`bundle_digest.py`) covers candidate edges, so a change in them is a result change
like any other.

## Status of the numbers

A sheet whose labeller is an AI model is a **provisional** baseline: useful for ranking where the engine is weak
and for catching regressions, not a published accuracy claim. A claim made outside this repository needs a human
labeller, or a human audit of a random subset of an AI-labelled sheet with the agreement rate stated.
