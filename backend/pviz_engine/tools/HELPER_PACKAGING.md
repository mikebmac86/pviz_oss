# PViz external helper packaging convention (PVIZ-032)

PViz runs four native/external parser helpers. Linux and Windows build
products of each helper are kept side by side in this tree. The table below
fixes which name each platform executes. The code form of this table is
`HELPER_SPECS` in `saas_analyzer/analyzer/helper_resolution.py`, and
`tests/test_pass45_helper_infrastructure.py` checks this document against it.

## Platform-specific names

Paths are relative to the analyzer backend root (`backend/`). The first row
of a helper wins when it has several.

| Helper | POSIX (Linux) artifact | Windows artifact | Kind |
|---|---|---|---|
| goextract | `tools/goextract/goextract` | `tools/goextract/goextract.exe` | Go static binary (ELF / PE32+) |
| kotlinparser_cli | `tools/kotlinparser_cli/build/install/kotlinparser_cli/bin/kotlinparser_cli` | `tools/kotlinparser_cli/build/install/kotlinparser_cli/bin/kotlinparser_cli.bat` | Gradle `installDist` launcher (sh / bat) plus `lib/*.jar`, needs a JVM |
| pviz-ruby-extract | `tools/rubyextract/bin/pviz-ruby-extract` | `tools/rubyextract/bin/pviz-ruby-extract.bat` | Ruby launcher; `bin/` is optional and preferred when present |
| pviz-ruby-extract | `tools/rubyextract/exe/pviz-ruby-extract` | `tools/rubyextract/exe/pviz-ruby-extract.bat` | Ruby launcher (deployed location), needs `ruby` |
| rustparser_cli | `tools/rustparser_cli/target/release/rustparser_cli` | `tools/rustparser_cli/target/release/rustparser_cli.exe` | cargo release binary (ELF / PE32+) |
| rustparser_cli | `tools/rustparser_cli/target/debug/rustparser_cli` | `tools/rustparser_cli/target/debug/rustparser_cli.exe` | cargo debug binary (fallback) |

## Which resolver may execute a helper

Only the trusted resolvers may choose the helper to execute:

- Go: `analyzer/go/go_helper_resolution.py::resolve_trusted_goextract_bin` (PVIZ-104).
- Kotlin, Ruby, Rust: `analyzer/helper_resolution.py::resolve_helper` (PVIZ-105/106/107).

Each resolver uses this order:

1. explicit configuration (`kotlinparser_cli_path`, `rubyparser_cli_path`,
   `rustparser_cli_path`, or the Go cfg value);
2. explicit environment override, where the first variable that is set wins:
   - Go: `PVIZ_GOEXTRACT_BIN`, then `PVIZ_GOEXTRACT_PATH`;
   - Kotlin: `PVIZ_KOTLINPARSER_BIN`;
   - Ruby: `PVIZ_RUBYPARSER_BIN`, then `PVIZ_RUBY_EXTRACT`;
   - Rust: `PVIZ_RUSTPARSER_BIN`, then the legacy aliases `PVIZ_RUSTPARSER_CLI`,
     `PVIZ_RUSTPARSER_CLI_PATH` and `RUSTPARSER_CLI`;
3. the analyzer-relative native artifact from the table, under the single
   analyzer backend root only (never an ancestor directory);
4. `PATH`, for Kotlin/Ruby/Rust only, and only when the operator sets
   `PVIZ_HELPER_ALLOW_PATH=1`. Go never consults `PATH`;
5. otherwise unavailable. Nothing is executed, and engine status reports the
   language as unavailable/degraded.

An explicit configuration or environment value that is set but unusable
(missing, a directory, or a wrong-platform artifact) is a bad configuration.
It resolves to unavailable and never falls through to a later stage. The
scanned repository is data. No resolver takes a scan-root argument, and a
relative path is never resolved against the process working directory.

Engine status (`core/language_engine_status.py`) reports the helper that the
bucket actually executed in this run, with its source. Before any execution
it reports the result of the same resolver.

## Wrong-platform artifacts

- On POSIX hosts, a `.exe`, `.bat`, `.cmd`, `.dll` or `.pdb` file, or any
  file that starts with the PE `MZ` header, is never selected. On Windows
  hosts, an ELF image is never selected.
- Implicit discovery ignores them. If they are the only artifacts present,
  engine status reports "only a wrong-platform ... artifact is present"
  (Go/Rust) and the language is unavailable.
- An explicit override that points at one is unavailable (see above).
- Coexisting build by-products are never selected, because they never carry
  the native name exactly:
  - `*.pdb`, cargo `*.d` files and `target/*/deps`;
  - the historical goextract snapshots `goextract.bak_*`, `goextract.new`,
    `goextract.pre-*` and `goextract.v1-*`.

  Keep them only as rollback/forensic material. Do not deploy them as
  helpers.

## Build and deployment

Rebuild the artifact for the platform you deploy on. A rebuild for one
platform must not delete or overwrite the other platform's artifact.

The canonical way to rebuild the compiled helpers is, from
`saas_analyzer/`:

    python -m analyzer.helper_build_identity build

It rebuilds goextract for Linux and Windows, rustparser_cli for the host
(and for Windows only when a Windows Rust target is installed), and records
their build identity (next section). The per-helper commands below are what
it runs.

| Helper | Linux build (in its tool directory) | Windows build |
|---|---|---|
| goextract | `go build -o goextract *.go` | `GOOS=windows GOARCH=amd64 go build -o goextract.exe *.go` |
| kotlinparser_cli | `./gradlew installDist --offline` (writes both launchers) | `.\gradlew.bat installDist` |
| pviz-ruby-extract | none (scripts), needs the `prism` gem | none |
| rustparser_cli | `cargo build --release --offline` | `cargo build --release` on Windows (writes `.exe` + `.pdb`) |

Rationale: the analyzer tree is shared between a Linux VM deployment and
Windows developer checkouts. Platform selection by exact native name keeps
both sets of artifacts in place without either platform executing the
other's binary. A deployment is valid when the native artifact for the host
platform exists and its build identity is not stale.

## Build identity and Windows support (PVIZ-158)

Timestamps do not decide freshness. `tools/HELPER_BUILD_IDENTITY.json`
records, for each built artifact of goextract, rustparser_cli and (PVIZ-247)
the Gradle helpers kotlinparser_cli and javaparser_cli, the artifact digest
and the source digest it was built from. The source digest is a sha256 over
the helper's build inputs (relative path and content sha256 of each file,
sorted by path):

- goextract: every `*.go` file in `tools/goextract` (and `go.mod`/`go.sum` when present);
- rustparser_cli: `Cargo.toml`, `Cargo.lock` and `src/**/*.rs`;
- kotlinparser_cli, javaparser_cli: `build.gradle`, `settings.gradle`,
  `gradle.properties` (when present),
  `gradle/wrapper/gradle-wrapper.properties` and `src/**/*`.

The artifact digest of a native binary is its sha256 (manifest `sha256`).
A jar carries entry timestamps, so the JVM helpers are identified by a
content digest instead (manifest `content_digest`; `sha256` is kept for
information):

- javaparser_cli `build/libs/pviz-javaparser-cli-all.jar`: sha256 over the
  jar's file entries (name + content sha256, sorted by name);
- kotlinparser_cli `build/install/kotlinparser_cli/bin/kotlinparser_cli`
  and `.bat`: the launcher bytes, the entry content digest of the helper's
  own `lib/kotlinparser_cli-*.jar`, and the sha256 of every third-party
  `lib/*.jar` (unchanged copies of the Maven artifacts that `build.gradle`
  pins).

`python -m analyzer.helper_build_identity build kotlinparser_cli
javaparser_cli` runs `./gradlew installDist|fatJar --offline` and records
them; `build` with no names rebuilds everything this host can build.

`analyzer/helper_build_identity.py::artifact_identity` gives each artifact
one verdict:

- **fresh**: its sha256 is recorded with the current source digest;
- **stale**: its sha256 is recorded with another or an unknown source
  digest, so it is proven to come from other source;
- **unrecorded**: its sha256 is not recorded (for example a local developer
  build). Nothing is proven, and it stays selectable.

Implicit analyzer-relative discovery never selects a stale artifact (both
resolvers skip it, and the Go runner gets a path that does not exist; the
bundled javaparser jar is skipped by `javaparser_engine._jar_path`), and
engine status names the stale artifact. Explicit configuration/environment
overrides are not checked.

Supported prebuilt platforms (`PREBUILT_PLATFORMS`):

| Helper | Linux | Windows |
|---|---|---|
| goextract | prebuilt, kept fresh | prebuilt, kept fresh: every Linux rebuild also cross-builds `goextract.exe` (pure Go, `CGO_ENABLED=0`) |
| rustparser_cli | prebuilt, kept fresh | host-built: the Linux build host has no Windows Rust target, so Windows hosts run `cargo build --release` themselves |
| kotlinparser_cli | prebuilt, kept fresh (`installDist` writes both launchers) | prebuilt, kept fresh (`kotlinparser_cli.bat`) |
| javaparser_cli | prebuilt fat jar (platform `jvm`, runs on any host with a JVM) | same jar |

The checked-in `rustparser_cli.exe` files under `target/release` and
`target/debug` are pre-manifest Windows builds from 2025-08-16 (PASS-5 era).
They are recorded as stale with an unknown source, so they are never selected.
A Windows host that rebuilds them gets an unrecorded artifact, which is
selected. Running the build command on Windows records it as fresh.

`python -m analyzer.helper_build_identity check --strict` exits non-zero
when any artifact of a prebuilt platform is not fresh. After editing
`tools/goextract/*.go`, `src/*.rs`, the Cargo files, or a Gradle helper's sources/build
files, run `build` so that the identity and both goextract platforms follow
the source.

Engine status (`meta.language_analysis`) names analyzer-relative helpers as
`<analyzer>/tools/...` (PVIZ-240), so bundles from the same analyzer build
installed at different paths are identical; the absolute paths are in the run
log (`LANGUAGE_STATUS:analyzer_paths`, and the bucket logs).

Kotlin batch mode (PVIZ-031) runs `kotlinparser_cli --files-from <list>`. A
launcher built before PASS-45 does not support it. The analyzer then falls
back to one JVM per file, and the results are unchanged.
