# License texts

| File | Applies to | Source |
|---|---|---|
| [`../LICENSE`](../LICENSE) | The PViz software (AGPL-3.0-only) | Unmodified GNU AGPL v3 text |
| [`CC-BY-4.0.txt`](CC-BY-4.0.txt) | The written content named in [`../NOTICE`](../NOTICE) | SPDX license-list-data v3.29.0 (`text/CC-BY-4.0.txt`) |
| [`OFL-1.1.txt`](OFL-1.1.txt) | The Geist and Geist Mono fonts (copyright line is in `NOTICE`) | SPDX license-list-data v3.29.0 (`text/OFL-1.1.txt`) |

The license files of the toolchains and libraries that the backend image bundles (Node.js, TypeScript's third-party
notices, the .NET runtime, the Go standard library, the Rust crates linked into the Rust helper and the jars of the Java
and Kotlin helpers, plus the Apache-2.0 and LGPL-2.1 texts) are copied into the image at `/opt/pviz-ref/licenses/` when it
is built (`backend/Dockerfile`). Python and npm packages carry their own license files in their installed metadata.
Third-party license texts for everything else are those of the upstream projects at the versions listed in
[`../docs/THIRD_PARTY_INVENTORY.md`](../docs/THIRD_PARTY_INVENTORY.md).
