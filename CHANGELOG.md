# Changelog

PViz has no version numbers yet. The hosted service is released from `main` as dated releases (`s2-NN`), and this
file lists them, newest first, with the changes that matter to someone reading analysis results marked **(results)**.
Changes inside a release are in the Git history. It was written on 2026-12-30 from the release records, and the
entries before s2-13 are shorter than later ones.

## Unreleased (on `main`, not yet deployed)

Nothing yet.

## s2-23, 2027-01-02

A third view on the 3D viewer's repository map, **Top-down from the entry points**. Files are stacked in layers, one disc
per layer: tests on a band at the top (they depend on the code), then the entry points (non-test files nothing else
depends on), then each file at the length of its longest dependency chain from an entry point. Longest rather than
shortest, because with shortest distances 40 to 60% of the links on the sample maps pointed up or sideways; with longest
chains every link that counts points down on all twelve, once each import loop is treated as one unit. A directory keeps
the same sector on every disc, so it reads as a column; arrowheads show on the selected file's links; the depth slider
counts layers and the file card names the layer. Entry points are inferred from the links, so some are noise (example
programs, response classes). Frontend only; the backend image was rebuilt with no code change; no migration.

## s2-22, 2027-01-02

The 3D viewer's symbol-calls view has its own layout: the functions that call the symbol are a disc on the left, the
symbol is in the middle and the functions it calls are a disc on the right, with arrows running left to right and the
functions grouped by file (a new "File" grouping). Before, every caller and callee sat on one spherical shell. A new
Node names choice (selection and neighbours, every node, or none) lets you turn node names off; by default a short slice
names every node and a larger one does not. Frontend only; the backend image was rebuilt with no code change; no migration.

## s2-21, 2027-01-02

In the 3D viewer, a repository map now opens with every link drawn (it hid them on maps of more than 1,500 links, and
only the first map opened in a visit decided that for the rest; the limit is now 12,000, and BookStack's 8,479 links
still turn at 40 frames a second without a graphics card). It also fixes the View choice, which opened blank on a map
that has an import loop (from s2-20). Frontend only; the backend image was rebuilt with no code change; no migration.

## s2-20, 2027-01-02

The 3D viewer reads five more kinds of slice. On a repository map, an **Import loop** view draws one import cycle as a
knot inside the faint rest of the repository. A **request path** follows one route or entry point through the code it
reaches, with the tests that reach it and what it touches (database tables, events, gRPC methods, jobs and calls to other
services, where the slice has them). **Symbol calls** draws one function with its callers and callees. **Unused code** and
**Changes** between two revisions are overlays on the map (added, changed and removed files, new and removed links). The
slicer's edge-list slice now carries the analyzer's own cycle membership and says which links do not count toward a cycle
(test-only code, module declarations), so a cycle can be drawn without recomputing it. **(results)** A reader that
recomputed cycles from the plain edge list found larger ones than the analyzer reports in Rust, Kotlin and Go (tokio: 365
files against 307). The samples grew from 43 to 77 (plus the full versions): two of the new ones are the project's own
commits, and one is a small synthetic app written to show a database and events. The backend image carries the slicer
change (slices made on the hosted service now include the cycle block); no migration.

## s2-19, 2027-01-01

The top navigation lists the Explorer and the 3D viewer (they were only in the footer). With eight links the bar no longer
fits on a tablet-width screen, so the links move into the menu below 1024 px instead of below 768 px. No backend change.

## s2-18, 2027-01-01

A 3D slice viewer (prototype). `/slice-viewer` is public and shows 43 sample slices of the showcase projects (and a
full, untrimmed version of the 14 the slicer had capped) as 3D graphs in the browser: blast radius, neighborhood,
repository map, shortest path, affected tests, duplicated code and external dependencies. `/slices/viewer`, behind
sign-in like the rest of `/slices`, also loads a slice file of your own; the file is read in the browser and nothing is
uploaded. Both pages carry a card saying it is a prototype, and the footer and the Slicer page link to it. The
development tools were updated for six security advisories (cross-spawn, js-yaml and minimatch; none of them runs in
production). The backend image was rebuilt with no code change, so it carries refreshed operating-system packages. No
change to analysis results, and no migration.

## s2-17, 2026-12-31

The first release built from the public repository. The site now says it is open source: a dismissible notice on the
public pages, a "Source code" link in the footer of every page and in the footer of the signed-in app, a new FAQ entry,
a paragraph on the About page and a line in the Terms that separates the software license from the terms of the hosted
service. The feedback answer names the issue tracker and private security reporting. The GitHub and GitLab icons in the
site are replaced by one neutral repository icon. The frontend image runs Node 26 (LTS) instead of Node 20, which
reached end of life in April 2026. The backend image also carries the license files of the Rust crates and of the Java
and Kotlin jars, and the C# helper is built on the .NET 8.0.428 SDK. No change to analysis results. Test tooling was
upgraded (Vitest 5, jsdom 31, jest-dom 8, lucide-react 1) and does not ship in the images.

## s2-16, 2026-12-31

Community and legal documents (contributing guide, security policy, trademark policy, contributor agreement, code of
conduct, rebranding guide, support notes), a README with screenshots, the capability table, example output and limits, and a
one-line license header on every source file. Dependencies: the Python group (23 updates), `rq` 3.1, `cryptography` 51,
`croniter` 7, `js-yaml` 3.15.3, and GitHub Actions. The sign-up mail footer no longer says "All rights reserved". The login
page reads an OAuth error at first render instead of in an effect.

## s2-15, 2026-12-30

Open-source preparation: the repository documents, a clean-export tool, third-party license files copied into the
backend image, and pinned GitHub Actions. Sign-up and password-reset mails are now sent after the response, so a slow
mail server no longer slows the request.

## s2-14, 2026-12-30

The per-analysis sandbox runs under gVisor (`runsc`) with a 1.5 CPU cap.

## s2-13, 2026-12-30

Security hardening from a four-part review: bounded matching of ignore patterns, an allowlist for the environment
passed to `git`, a policy for the production signing secret, localhost origins only in non-production, rate limits on
the OAuth routes, fixed error messages, HSTS (30 days), private-repository tokens discarded when a job ends. New
accounts now set their password when they verify their email, not at sign-up.

## s2-12, 2026-12-17

Site copy names GitHub, GitLab and Bitbucket as supported hosts.

## s2-11, 2026-12-17

Clones are bounded while they download. GitLab.com and Bitbucket Cloud repositories, public and private, can be
analyzed. Database migration 0006.

## s2-10, 2026-12-15

Redrawn slideshow, plainer copy, navigation fix.

## s2-09, 2026-12-15

Frontend overhaul. Database migration 0005.

## s2-08, 2026-12-14

The compressed bundle format was retired. A Swift macro fix **(results)**. Database migration 0004.

## s2-07, 2026-12-12

Call-graph accuracy overhaul **(results)**: a type-checker oracle for measurement, C/C++ macro invocations reported as
their own status, calls chosen at run time reported as `DYNAMIC` rather than as edges. The demo archive was added.

## s2-06, 2026-12-08

Container hardening and database migration 0003.

## s2-05 and s2-04, 2026-11-03

Call-graph engine work and refreshed demos **(results)**. Java test files are now analyzed by default **(results)**.
Engine and frontend modularization.

## s2-03, 2026-11-02

First production release of the free hosted service.
