# Third-party inventory (open-sourcing assessment)

Prepared 2026-12-17. Sources: lockfiles and Dockerfiles in this repo, license metadata read from the locally built backend
image (`pviz-js/backend:rp`, run with no network) and from `frontend/package-lock.json`, then upstream LICENSE files read
from GitHub (public text files only) at the exact version, tag or commit PViz uses wherever one is pinned.
**Verified** = read from package metadata or the upstream LICENSE/crates.io record. Every row below is now verified except where a
row says otherwise. Showcase repositories are the exception: no commit is pinned for them, so their current default branch
was read.

The engine and the PViz-written helpers (goextract, rubyextract, csharpextract, phpextract wrapper, rustparser_cli,
javaparser_cli and kotlinparser_cli wrappers, ts_oracle/oracle.js) are the owner's own work; no license question there.

## 1. This repository's own license files

`LICENSE` (GNU AGPL v3 only), `NOTICE` (copyright, the CC-BY-4.0 grant for written content, trademark carve-out and
the third-party notices below), `CLA.md` (contributor agreement), `TRADEMARK.md` (name and logo). The PHP helper's
`composer.json` declares `AGPL-3.0-only`.

## 2. Python (backend image) - verified, 55 packages

Permissive (MIT, BSD, Apache-2.0, ISC, PSF, Unlicense, MIT-0): 49 packages, including fastapi, starlette, uvicorn,
SQLAlchemy, alembic, pydantic, PyJWT, cryptography (Apache-2.0 OR BSD-3-Clause), httpx, redis, rq, boto3, tree-sitter 0.25.2,
libclang 18.1.1 (Apache-2.0; LLVM exception).

Needs a note:

| Package | License | Note |
|---|---|---|
| psycopg 3.3.6, psycopg-binary | LGPL-3.0-only | Used as an unmodified library. Fine under any license; keep the notice; do not modify and ship. |
| psycopg2-binary 2.9.13 | LGPL with exceptions | Same. Both psycopg2 and psycopg 3 are installed; check whether both are needed. |
| certifi 2026.10.23 | MPL-2.0 | File-level copyleft; unmodified, so notice only. |
| fastapi-limiter 0.1.6 | Apache-2.0 | Package metadata disagreed with itself (a classifier says "Other/Proprietary"). Checked 2026-12-17: upstream `long2ice/fastapi-limiter` LICENSE is Apache-2.0 at tag v0.1.6 and at HEAD, and GitHub detects Apache-2.0. The classifier is a metadata error. |
| tree-sitter-language-pack 1.8.1 | MIT | Grammars it downloads were checked: all MIT (section 5). |

## 3. Frontend npm - verified from lockfile (761 packages, 210 production)

Production set: MIT 168, Apache-2.0 16, ISC 5, BSD 4, 0BSD 1, plus the items below.

| Package | License | Note |
|---|---|---|
| `@img/sharp-*` (libvips builds, 10 packages + 4 wasm/win32 variants) | LGPL-3.0-or-later (some AND Apache-2.0/MIT) | Optional platform builds pulled by Next.js image handling; one linux-musl variant reaches the image. Dynamic library; notice only. |
| next-mdx-remote 6.0.0 | MPL-2.0 | Direct dependency. Unmodified; notice only. |
| caniuse-lite | CC-BY-4.0 | Data; needs attribution. |

Direct dependencies: clsx, gray-matter, jose, lucide-react, next, next-mdx-remote, react, react-dom, remark-breaks, remark-gfm.
Dev-only packages (551) are not redistributed; they include 13 more MPL-2.0 and 5 BlueOak entries.

## 4. Helper toolchains (what the backend image carries)

| Component | Version | License | Basis |
|---|---|---|---|
| nikic/php-parser | 5.6.2 | BSD-3-Clause | verified (composer metadata) |
| Roslyn (Microsoft.CodeAnalysis.CSharp/Common) | 4.12.0 | MIT | verified: dotnet/roslyn License.txt (current main; version from `packages.lock.json`) |
| .NET runtime and System.* assemblies (helper is published **self-contained**) | SDK 8.0.427 | MIT | verified: dotnet/runtime LICENSE.TXT at v8.0.0 and main. The runtime is redistributed in the image, and the repo ships a `THIRD-PARTY-NOTICES.TXT` for libraries inside it; that file must travel with it. |
| JavaParser (core, symbol-solver) | 3.26.3 | Apache-2.0 OR LGPL-3.0 (dual) | verified at tag javaparser-parent-3.26.3: LICENSE says the user chooses; LICENSE.APACHE and LICENSE.LGPL both present. Choose Apache-2.0. |
| kotlin-compiler-embeddable | 2.1.20 | Apache-2.0 | verified at tag v2.1.20 (`license/LICENSE.txt`). The compiler bundles third-party libraries listed in `license/README.md` under their own licenses; carry that list. |
| gson | 2.11.0 | Apache-2.0 | verified at tag gson-parent-2.11.0 |
| Rust crates (crates.io record for each locked version): itoa 1.0.10, proc-macro2 1.0.76, quote 1.0.35, serde 1.0.195, serde_derive 1.0.195, serde_json 1.0.111, syn 2.0.48 | per Cargo.lock | MIT OR Apache-2.0 | verified |
| ryu 1.0.16 | per Cargo.lock | Apache-2.0 OR BSL-1.0 | verified (BSL-1.0 is the Boost license, not the Business Source License) |
| unicode-ident 1.0.12 | per Cargo.lock | (MIT OR Apache-2.0) AND Unicode-DFS-2016 | verified; carry the Unicode notice |
| Go toolchain; Go standard library **source copied into the image** | go1.27.5 | BSD-3-Clause | verified: golang/go LICENSE (master); goextract imports only the standard library (verified) |
| Ruby prism gem (checksum pinned) | 1.9.0 | MIT | verified at tag v1.9.0 |
| Node.js (`bin/node` only) | v26.13.1 | MIT, plus bundled components under other licenses | verified at tag v26.13.1: the LICENSE file (152 KB) lists MIT, Apache-2.0, BSD-3, ISC, Unicode and a GPL-licensed build helper among its bundled parts. Ship Node's LICENSE file with the binary. |
| TypeScript (`lib/` copied into the image) | 6.0.3 | Apache-2.0 | verified at tag v6.0.3; `ThirdPartyNoticeText.txt` (MIT, Unicode) must go with it |
| typeshed-client wheel, used to build `python-std.json.gz` | 2.7.0 | MIT | verified at tag v2.7.0. The typeshed stubs inside: python/typeshed LICENSE is MIT plus Apache-2.0 for the stubs; some third-party stubs carry their own license headers. |
| `rust-std.json.gz` (built from the Rust standard library) | rustc 1.83.0 | MIT OR Apache-2.0 | verified at tag 1.83.0. The repo's COPYRIGHT file also lists third-party parts (BSD, Unicode, LLVM-exception) under their own licenses. |
| libclang wheel (clang front end) | 18.1.1 | Apache-2.0 WITH LLVM-exception | verified: the wheel project's LICENSE.TXT and llvm-project at llvmorg-18.1.1 |

The two `*-std.json.gz` packs are generated data derived from those projects; they need attribution if redistributed.

## 5. Tree-sitter grammars - checked 2026-12-17, all MIT

`tree-sitter-language-pack` 1.8.1 ships no grammars. `backend/Dockerfile` downloads a prebuilt bundle from the pack's GitHub
release at image-build time and pins it by checksum (`backend/grammars/*.sha256`). The wheel carries no per-grammar license
files, so I checked upstream. The engine requests 19 grammars (`REQUIRED_GRAMMARS` in `services/grammar_check.py`), built from
17 upstream repositories. The pack's `sources/language_definitions.json` at tag v1.8.1 gives each repo and exact revision; I
fetched the LICENSE file at that revision for each and matched the license text (network read of public text files only).

| Grammar(s) | Upstream repo | Result |
|---|---|---|
| javascript | tree-sitter/tree-sitter-javascript | MIT |
| typescript, tsx | tree-sitter/tree-sitter-typescript | MIT |
| html | tree-sitter/tree-sitter-html | MIT |
| vue | tree-sitter-grammars/tree-sitter-vue | MIT |
| svelte | Himujjal/tree-sitter-svelte | MIT |
| astro | virchau13/tree-sitter-astro | MIT |
| go | tree-sitter/tree-sitter-go | MIT |
| java | tree-sitter/tree-sitter-java | MIT |
| kotlin | fwcd/tree-sitter-kotlin | MIT |
| rust | tree-sitter/tree-sitter-rust | MIT |
| ruby | tree-sitter/tree-sitter-ruby | MIT |
| proto | coder3101/tree-sitter-proto | MIT |
| prisma | LumaKernel/tree-sitter-prisma | MIT |
| c, cpp | tree-sitter/tree-sitter-c, tree-sitter-cpp | MIT |
| swift | alex-pinkus/tree-sitter-swift | MIT |
| scala | tree-sitter/tree-sitter-scala | MIT |

The pack itself (kreuzberg-dev/tree-sitter-language-pack, LICENSE at v1.8.1) is MIT. No grammar is copyleft. Obligation: keep
each copyright notice (17 different copyright holders) in the NOTICE file. Two caveats I did not check: the pack is the
builder of the shipped binaries (I read its source definitions, not its build output), and a grammar repo can contain a
vendored file under a different license (rare in these; not searched). The license texts are saved locally in the
scratchpad of the session that produced this file, not in the repo.

## 6. Operating-system layer (matters only if images are published)

Read from the image's own `/usr/share/doc/<package>/copyright` files (offline, verified):

| Package | Licenses listed by Debian |
|---|---|
| git 2.47.3 | GPL-2 / GPL-2+ (most files), LGPL-2.1+, Expat (MIT), ISC and others |
| openjdk-21-jre-headless | GPL-2 with Classpath exception, plus MIT, BSD-3, LGPL-2.1 parts |
| ruby 3.3 | RubyLicense (the package also pulls ruby-csv, webrick, rubygems and others, each with its own file) |
| php8.4-cli / php8.4-common (`php-cli` is a meta-package) | PHP-3.01, Zend-Engine-2.00, BSD-2, BSD-3, Expat |
| libc6 | LGPL (with GPL-2+ and Unicode parts) |
| libssl3t64 | Apache-2.0 |
| libpq5 / libpq-dev | PostgreSQL and BSD-3 |
| curl / libcurl | curl license (MIT-style) plus ISC, X11 and others |
| gcc-14 / build-essential | GPL-3 with the GCC runtime exception (not read; the package has no `copyright` file of its own) |

Publishing only the source redistributes none of these. Publishing the Docker image does, and then source-offer and notice
obligations apply (git, OpenJDK, glibc and the compiler are the ones that carry them). Recommendation: publish source and
Dockerfiles, not prebuilt images.

## 7. Third-party content in the repository

| Area | What it contains | Concern |
|---|---|---|
| `frontend/public/demos/2026-12-12/*` (14 projects: alamofire, arrow, bookstack, eshop, fastify, flask, gitbucket, gson, jq, leveldb, lobsters, prometheus, supermemory, tokio) and `demos/archive/*` | PViz output JSON (names, paths, call edges, metrics, some docstring text). No source files (verified for flask). | Facts about the projects plus short docstring excerpts. Credit each project and its license. Verified 2026-12-17 by reading each LICENSE at the commit the demo analyzed: flask, leveldb, lobsters are BSD-3; alamofire, bookstack, eshop (dotnet/eShop), fastify, supermemory, tokio are MIT; gitbucket, gson, prometheus (also has a NOTICE file), arrow (arrow-kt/arrow, the Kotlin library, not Python's Arrow) are Apache-2.0. Details: `arrow`'s LICENSE also reproduces notices for code derived from Cats (MIT), Scalaz (BSD) and Katalyst, so credit those with it. `jq` (jqlang/jq) is MIT with a bundled BSD-2 component. |
| `frontend/public/samples/slice-viewer/*` (99 files: slices of the same 14 projects as the demos, of two pairs of commits of this repository, and of one synthetic example app, for the 3D slice viewer) | PViz slice JSON (names, paths, dependency edges, counts, function and test names, and the analyzer's one-line reasons for unused-code findings). Duplicated-code slices carry, per group, the first line of the repeated block with identifiers replaced by `ID` (one line, not the block). No source files. | Facts about the projects plus one-line excerpts. The same projects and licenses as the demos row above, so the credit in `NOTICE` section A covers them; the commit pairs are this repository's own (AGPL-3.0-only) and the example app was written for the purpose. Produced 2027-01-01 by re-slicing the demos' own bundles and analyzing the other two locally. |
| `frontend/public/showcases/*` | 8 showcases over fastapi, scrapy, vscode, caddy, micrometer, kotlinx, textual, huginn, ripgrep, vite; 140 `.jsonl` model-session transcripts, 259 `.md`, 21 PDFs | Transcripts and snapshots can quote source verbatim. Verified 2026-12-17 against each project's current LICENSE (no commit is pinned for showcases): caddy, micrometer (also a NOTICE file), kotlinx.coroutines are Apache-2.0; textual, huginn, vite, fastapi, vscode are MIT; scrapy and starlette are BSD-3; ripgrep is dual-licensed Unlicense or MIT. All permissive, so redistribution with attribution is allowed. VS Code's name/marks are Microsoft's. |
| `tests/engine/fixtures` | 51 small files, 55 KB, written for tests | No concern found. |

## Licence files that ship with the images (2026-12-30)

`backend/Dockerfile` now copies into `/opt/pviz-ref/licenses/`: Node.js's `LICENSE` (it lists the components bundled in the
binary), TypeScript's `ThirdPartyNoticeText.txt`, the .NET runtime's `LICENSE.txt` and `ThirdPartyNotices.txt`, and the Go
`LICENSE`. The Node and Go stages were built and checked locally; the .NET copy was not run locally (the SDK image was not
pulled) and is first exercised by CI.

Added 2026-12-31: the same directory now also holds
- `rust/`: the nine crates linked into `rustparser_cli` (found with `cargo tree -e normal`), each with the `LICENSE`,
  `COPYING` and `NOTICE` files it ships, and `CRATES.txt` with every crate's declared license;
- `java/` and `kotlin/`: for each jar on the helper's runtime classpath (10 each, listed by Gradle), the license and notice
  files found inside the jar and the dependency's `.pom`, which names the license it is published under, and `JARS.txt`
  listing what was found. The build fails if a jar has neither (`backend/pviz_engine/tools/collect_jar_licenses.py`);
- `texts/`: the full Apache-2.0 and LGPL-2.1 texts (SPDX license-list-data v3.29.0), which most of those notices refer to.

All three stages were built and checked locally; the listings above are what they produced.

## Inferred revisions of the June 2026 showcase repositories (2026-12-30)

The showcases did not record the commit they analyzed. The bundles hold no content hashes and no source, so the
revision was inferred, not checksummed: each bundle's recorded file list (`discovery_manifest`) was compared with the
file tree of every first-parent commit of the upstream default branch up to the bundle's `generated_at` time
(2026-06-15, UTC), and ties were broken by comparing the bundle's per-file line counts with the upstream blobs of the files
that differ between the tied commits. "Exact" below means zero differences in both tests; it does not mean proven.
The licences were read from each project's current license file (see the showcase row above); the candidate commits sit days apart, and a licence change between them is unlikely but was not checked.

| Project (path in `inputs/`) | Inferred commit | Confidence |
|---|---|---|
| Textualize/textual | `182277f69011ba0b9665a9a1b1b0c3e89630e913` (2026-05-19, merge of PR #6546) | Unique: the only commit with an identical file list and line counts |
| Kotlin/kotlinx.coroutines | `8564f65764d3d05893cec026c6e94250e2b23874` (2026-05-07, "Version 1.11.0") or `a4c6af96c15fe30f5d4e8b810ea74f8babd5805c` (merge on the same day) | Two candidates, code identical in the files compared |
| huginn/huginn | `10d1bfa076fe0f1771cf22f1a1a2dcaf407cf1f6` (2026-06-12) or `b7ad1667a33d9bd376e0fa406e1bf149e0034164` (2026-06-12, lock-file maintenance) | Two candidates; they differ only in `package-lock.json` |
| BurntSushi/ripgrep | `43e2f08edef8c00e5d7719212c3e6a869bca1151` or `82313cf95849bfe425109ad9506a52154879b1b1` (2026-06-05) | Two candidates; they differ only in `crates/ignore/Cargo.toml` |
| caddyserver/caddy | any of five commits from 2026-06-12 to 2026-06-15, newest `ae9bc028e68cf4c49aa42c6549a64293029aff02` | The bundle's 48 code files are identical across all five; cannot narrow further |
| micrometer-metrics/micrometer | any of about 15 commits from 2026-06-08 to 2026-06-15, mostly dependency bumps; newest checked `030d976d4d4e5140981a6e667a189467346a4d47` | The bundle's code files are identical across all of them |
| vitejs/vite | one of five commits on 2026-06-15; best guess `456901bb64de3f7c116e2c6cc1f9624d131b52f3` | **Weak**: the file lists differ by 31 paths from every commit and one line count disagrees, so the clone may not have been the default branch's tip |

The three older showcases are covered by what they published (checked 2026-12-31, from the showcase files and the GitHub
API; nothing was cloned):

| Showcase | Revision | Confidence |
|---|---|---|
| fastapi/fastapi progression (2026-02) | The release tags `0.85.2` and `0.104.1`, which the showcase names | Exact (named by the showcase); both tags exist upstream |
| microsoft/vscode slicing (2026-05, addendum 2026-10) | `e78dfbd537bc7d1252146b628d865acd09685ec9` (2026-04-28, "agentHost: fix other cases of client-provided tools getting stuck (#312942)"), from `commit-recovery.txt` in the addendum's evidence archive | **Weak**: 67 commits between 2026-04-27 and 2026-04-30 contain every analyzed file; this one has the fewest line-count mismatches (55) and none is exact. `LICENSE.txt` at this commit is MIT, as listed in `NOTICE` |
| scrapy/scrapy SCC refactor (2026-04) | Not recoverable | The showcase is about the analysis framework's own iterations on a 428-file bundle; it publishes no file list or revision, and the bundle is not published |

Anyone who needs an exact revision for any of these should re-analyze a pinned commit rather than rely on this table.
