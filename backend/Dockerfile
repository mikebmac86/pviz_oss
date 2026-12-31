# ---------- stage 1: verified tree-sitter grammars ----------
# tree-sitter-language-pack 1.8.1 ships no grammars and downloads them from
# GitHub on first use. Fetch the required set once here, check it against the
# fixed checksums in grammars/, and ship only the verified files. At runtime
# XDG_CACHE_HOME points at a read-only copy, so analysis never downloads.
# See services/grammar_check.py.
FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS grammars_build
ENV XDG_CACHE_HOME=/opt/pviz-grammars \
    PIP_NO_CACHE_DIR=1
COPY services/grammar_check.py /src/grammar_check.py
COPY grammars/ /src/grammars/
RUN pip install --no-cache-dir tree-sitter-language-pack==1.8.1 \
    && python /src/grammar_check.py download \
    && cd /opt/pviz-grammars/tree-sitter-language-pack \
    && sha256sum --check --strict /src/grammars/tree-sitter-language-pack-1.8.1.bundle.sha256 \
    && rm -rf v1.8.1/bundles \
    && python /src/grammar_check.py verify /src/grammars/tree-sitter-language-pack-1.8.1.sha256


# ---------- stages 2a-2d: engine helpers ----------
# Parser helpers of the analyzer (backend/pviz_engine, the only analyzer), built
# from its own sources in pviz_engine/tools on the base images Phase 1 validated,
# pinned by digest. Each stage also writes /out/<helper>.txt (toolchain, build
# command): the runtime stage records them as the helpers' build identity
# (services/analyzer_engine.py).
FROM gradle:9.1.0-jdk17@sha256:ea24a69916fbe8840f85a0a7df253cd3c3d821adda1f6023ee10dcbe471c85d5 AS engine_javaparser_build
COPY pviz_engine/tools/javaparser_cli /src/tools/javaparser_cli
COPY pviz_engine/tools/collect_jar_licenses.py /usr/local/bin/collect_jar_licenses.py
WORKDIR /src/tools/javaparser_cli
RUN gradle --no-daemon fatJar \
    && mkdir -p /out \
    && printf '%s; %s\n%s\n' "$(gradle --no-daemon --version | grep '^Gradle ')" "$(java -version 2>&1 | head -1)" \
       "gradle --no-daemon fatJar (backend/Dockerfile engine_javaparser_build)" > /out/javaparser_cli.txt
# The license and notice files of the jars the helper ships (NOTICE, section B): its runtime classpath, from Gradle.
RUN printf '%s\n' 'allprojects { tasks.register("pvizRuntimeJars") { doLast { configurations.findByName("runtimeClasspath")?.files?.each { println it } } } }' > /tmp/jars.init.gradle \
    && gradle --no-daemon -q --offline -I /tmp/jars.init.gradle pvizRuntimeJars > /tmp/runtime-jars.txt \
    && python3 /usr/local/bin/collect_jar_licenses.py /tmp/runtime-jars.txt /out/licenses/java

FROM gradle:9.1.0-jdk17@sha256:ea24a69916fbe8840f85a0a7df253cd3c3d821adda1f6023ee10dcbe471c85d5 AS engine_kotlinparser_build
COPY pviz_engine/tools/kotlinparser_cli /src/tools/kotlinparser_cli
COPY pviz_engine/tools/collect_jar_licenses.py /usr/local/bin/collect_jar_licenses.py
WORKDIR /src/tools/kotlinparser_cli
RUN gradle --no-daemon installDist \
    && mkdir -p /out \
    && printf '%s; %s\n%s\n' "$(gradle --no-daemon --version | grep '^Gradle ')" "$(java -version 2>&1 | head -1)" \
       "gradle --no-daemon installDist (backend/Dockerfile engine_kotlinparser_build)" > /out/kotlinparser_cli.txt
# The license and notice files of the jars the helper ships (NOTICE, section B): its runtime classpath, from Gradle.
RUN printf '%s\n' 'allprojects { tasks.register("pvizRuntimeJars") { doLast { configurations.findByName("runtimeClasspath")?.files?.each { println it } } } }' > /tmp/jars.init.gradle \
    && gradle --no-daemon -q --offline -I /tmp/jars.init.gradle pvizRuntimeJars > /tmp/runtime-jars.txt \
    && python3 /usr/local/bin/collect_jar_licenses.py /tmp/runtime-jars.txt /out/licenses/kotlin

# goextract bakes this image's GOROOT (/usr/local/go) in at build time; the
# runtime stage ships that GOROOT's src/ for standard-library symbols.
# Accuracy overhaul (Go, 2026-12-10): 1.22 -> 1.27. The standard library a
# repository is written against is the current one (`t.Context()`, Go 1.24),
# and go/parser of 1.22 rejects newer syntax (generic type aliases, 1.24).
FROM golang:1.27-bookworm@sha256:d545147393d9f53226bb60624f0f53a6173493c9d3eb456ec800e15b9152036e AS engine_goextract_build
COPY pviz_engine/tools/goextract /src/tools/goextract
WORKDIR /src/tools/goextract
RUN go build -o /out/goextract *.go \
    && mkdir -p /out/licenses && cp /usr/local/go/LICENSE /out/licenses/go-LICENSE \
    && printf '%s\n%s\n' "$(go version)" "go build -o goextract *.go (backend/Dockerfile engine_goextract_build)" \
       > /out/goextract.txt

FROM rust:1.83-slim@sha256:540c902e99c384163b688bbd8b5b8520e94e7731b27f7bd0eaa56ae1960627ab AS engine_rustparser_build
COPY pviz_engine/tools/rustparser_cli /src/tools/rustparser_cli
WORKDIR /src/tools/rustparser_cli
RUN cargo build --release --locked \
    && mkdir -p /out \
    && printf '%s\n%s\n' "$(rustc --version)" "cargo build --release --locked (backend/Dockerfile engine_rustparser_build)" \
       > /out/rustparser_cli.txt
# The license files of the crates linked into the binary (NOTICE, section B): CRATES.txt lists each crate with the
# license it declares, and every LICENSE / COPYING / NOTICE file the crate ships is copied beside it.
RUN mkdir -p /out/licenses/rust \
    && cargo tree --locked --offline -e normal --prefix none --format '{p} | {l}' | sed 's/ (\*)//' | sort -u \
       | grep -v '^rustparser_cli ' > /out/licenses/rust/CRATES.txt \
    && sed 's/ | .*//' /out/licenses/rust/CRATES.txt | while read -r name ver _; do \
         ver="${ver#v}"; dest="/out/licenses/rust/$name-$ver"; mkdir -p "$dest"; \
         for d in "$CARGO_HOME"/registry/src/*/"$name-$ver"; do \
           for f in "$d"/LICEN[SC]E* "$d"/COPYING* "$d"/NOTICE* "$d"/UNLICENSE*; do [ -f "$f" ] && cp "$f" "$dest/" || true; done; \
         done; \
       done
# Accuracy overhaul phase 1 (L2): this toolchain's own standard-library sources (core / alloc / std), read by
# the std signature pack stage below. Sources only; nothing of them is compiled or run.
RUN rustup component add rust-src \
    && mkdir -p /out/rust-library \
    && cp -r "$(rustc --print sysroot)/lib/rustlib/src/rust/library/core" \
             "$(rustc --print sysroot)/lib/rustlib/src/rust/library/alloc" \
             "$(rustc --print sysroot)/lib/rustlib/src/rust/library/std" /out/rust-library/ \
    && rustc --version > /out/rust-library/toolchain.txt

# Accuracy overhaul phase 1 (L2): the Rust std signature pack (analyzer/rust/std_pack.py), built with the
# engine's own parser over the sources above; only the pack (~100 KB) reaches the runtime image.
FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS rust_std_pack
COPY --from=engine_rustparser_build /out/rust-library /build/library
COPY --from=engine_rustparser_build /src/tools/rustparser_cli/target/release/rustparser_cli /build/rustparser_cli
COPY pviz_engine/saas_analyzer/analyzer/rust/std_pack.py /build/std_pack.py
RUN PVIZ_RUST_STD_TOOLCHAIN="$(cat /build/library/toolchain.txt)" \
    python -B /build/std_pack.py build /build/library /out/rust-std.json.gz /build/rustparser_cli

# Accuracy overhaul phase 1 (L2): the Python standard-library signature pack (analyzer/python_std_pack.py), built from
# typeshed's stdlib stubs. typeshed-client is a pure-Python wheel (MIT) that bundles them; pinned by version and
# checked against its sha256. Only the stubs are read (parsed, never imported or run); only the ~180 KB pack reaches
# the runtime image.
FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS python_std_pack
ARG TYPESHED_CLIENT_VERSION=2.7.0
ARG TYPESHED_CLIENT_WHEEL_SHA256=97084e5abc58a76ace2c4618ecaebd625f2d19bbd85aa1b3fb86216bf174bbea
COPY pviz_engine/saas_analyzer/analyzer/python_std_pack.py /build/python_std_pack.py
RUN cd /tmp \
    && pip download --no-deps --disable-pip-version-check "typeshed-client==${TYPESHED_CLIENT_VERSION}" \
    && echo "${TYPESHED_CLIENT_WHEEL_SHA256}  typeshed_client-${TYPESHED_CLIENT_VERSION}-py3-none-any.whl" | sha256sum --check --strict \
    && python -c "import zipfile; zipfile.ZipFile('typeshed_client-${TYPESHED_CLIENT_VERSION}-py3-none-any.whl').extractall('/tmp/ts')" \
    && python -B /build/python_std_pack.py build /tmp/ts/typeshed_client/typeshed /out/python-std.json.gz

# Accuracy overhaul (2026-12-11, owner OK): the TypeScript type-checker oracle (analyzer/ts/ts_oracle.py,
# tools/ts_oracle/oracle.js). Node.js and the JavaScript TypeScript compiler, pinned by version and checked against the
# published sha256 (nodejs.org SHASUMS256.txt) / the registry's sha512 integrity; both releases older than two weeks.
# TypeScript 6.0.3 is the last release with the JavaScript compiler API (7.x is the native port). Only `bin/node` and
# TypeScript's lib/ reach the runtime image. The oracle reads the analyzed sources; it runs none of their code.
FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704 AS ts_oracle_runtime
ARG NODE_VERSION=v26.13.1
ARG NODE_LINUX_X64_SHA256=5c063e46bab0fbc1c17cc445d7ff129cbdcd0471be6ed83b6ab864f8143bc864
ARG TYPESCRIPT_VERSION=6.0.3
ARG TYPESCRIPT_SHA512=y2TvuxSZPDyQakkFRPZHKFm+KKVqIisdg9/CZwm9ftvKXLP8NRWj38/ODjNbr43SsoXqNuAisEf1GdCxqWcdBw==
RUN python - <<'PY'
import base64, hashlib, io, os, tarfile, urllib.request
node_v, ts_v = os.environ["NODE_VERSION"], os.environ["TYPESCRIPT_VERSION"]
node = urllib.request.urlopen(f"https://nodejs.org/dist/{node_v}/node-{node_v}-linux-x64.tar.xz").read()
assert hashlib.sha256(node).hexdigest() == os.environ["NODE_LINUX_X64_SHA256"], "node sha256 mismatch"
ts = urllib.request.urlopen(f"https://registry.npmjs.org/typescript/-/typescript-{ts_v}.tgz").read()
assert base64.b64encode(hashlib.sha512(ts).digest()).decode() == os.environ["TYPESCRIPT_SHA512"], "typescript sha512 mismatch"
os.makedirs("/out/node/bin")
os.makedirs("/out/licenses")
with tarfile.open(fileobj=io.BytesIO(node), mode="r:xz") as t:
    m = t.getmember(f"node-{node_v}-linux-x64/bin/node")
    with open("/out/node/bin/node", "wb") as f:
        f.write(t.extractfile(m).read())
    # Node's license file lists the licenses of the components bundled into the binary; it must accompany it
    with open("/out/licenses/node-LICENSE", "wb") as f:
        f.write(t.extractfile(t.getmember(f"node-{node_v}-linux-x64/LICENSE")).read())
os.chmod("/out/node/bin/node", 0o755)
with tarfile.open(fileobj=io.BytesIO(ts), mode="r:gz") as t:
    for m in t.getmembers():
        if m.name == "package/ThirdPartyNoticeText.txt":
            with open("/out/licenses/typescript-ThirdPartyNoticeText.txt", "wb") as f:
                f.write(t.extractfile(m).read())
        if m.isfile() and (m.name.startswith("package/lib/") or m.name in ("package/package.json", "package/LICENSE.txt")):
            dest = "/out/typescript/" + m.name[len("package/"):]
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(t.extractfile(m).read())
open("/out/versions.txt", "w").write(f"node {node_v}\ntypescript {ts_v}\n")
PY

# LANGUAGE-EXPANSION-01: the C# extractor (fork patch 0047). Locked restore of its own project only
# (Microsoft.CodeAnalysis.CSharp, from nuget.org at image build time), self-contained publish; the
# SDK's reference packs ship with it as the trusted references of its compilations. Analyzed
# repositories are never built or restored (no MSBuild at analysis time).
FROM mcr.microsoft.com/dotnet/sdk:11.0@sha256:d50f6bd1a60bcc7a16eb0ea542e5663a7ddba5308a35f106c53e5c4465873831 AS engine_csharpextract_build
COPY pviz_engine/tools/csharpextract /src/tools/csharpextract
WORKDIR /src/tools/csharpextract
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
RUN dotnet restore --locked-mode \
    && dotnet publish -c Release -o /out/csharpextract --no-restore \
    && mkdir -p /out/csharpextract/refs/netcore /out/csharpextract/refs/aspnetcore \
    && cp /usr/share/dotnet/packs/Microsoft.NETCore.App.Ref/8.0.*/ref/net8.0/*.dll /out/csharpextract/refs/netcore/ \
    && cp /usr/share/dotnet/packs/Microsoft.AspNetCore.App.Ref/8.0.*/ref/net8.0/*.dll /out/csharpextract/refs/aspnetcore/ \
    && mkdir -p /out/licenses \
    && cp /usr/share/dotnet/LICENSE.txt /out/licenses/dotnet-LICENSE.txt \
    && cp /usr/share/dotnet/ThirdPartyNotices.txt /out/licenses/dotnet-ThirdPartyNotices.txt \
    && printf '%s\n%s\n' "dotnet sdk $(dotnet --version)" \
       "dotnet publish -c Release (self-contained linux-x64, locked restore; backend/Dockerfile engine_csharpextract_build)" \
       > /out/pviz-csharp-extract.txt

# LANGUAGE-EXPANSION-01: the PHP extractor's pinned parser (fork patch 0050): nikic/php-parser 5.6.2
# from composer.lock, no scripts / plugins / dev packages, checked against its content digest.
FROM composer:2@sha256:e9b7acaf51666397cca0df2e570b7e1bf01a3bb8154737244025b6e215baaa0e AS engine_phpextract_build
ARG PHP_PARSER_TREE_SHA256=26a8a5b97f6196b9b0eaac2cc8cca0c2175acaff60af3b81901450904a7049c1
COPY pviz_engine/tools/phpextract/composer.json pviz_engine/tools/phpextract/composer.lock /src/tools/phpextract/
WORKDIR /src/tools/phpextract
RUN composer install --no-dev --no-scripts --no-plugins --no-interaction --no-progress \
    && test "$(cd vendor && find nikic/php-parser -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1)" \
       = "${PHP_PARSER_TREE_SHA256}"


# ---------- stage 3: runtime (api/worker) ----------
FROM python:3.12-slim@sha256:a0f57064cbdcd6285fa45f51237ab0b35ea8ebaed06a1f5973e89e19dfb86704

# GEM_HOME/GEM_PATH: the engine's private gem directory with prism 1.9.0 (below).
# No helper-path overrides: the analyzer resolves its own helpers under
# /app/pviz_engine/tools, with their build-identity check.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    XDG_CACHE_HOME=/opt/pviz-grammars \
    GEM_HOME=/opt/pviz-ref/gems \
    GEM_PATH=/opt/pviz-ref/gems

WORKDIR /app

# System deps:
#   - git: repo cloning
#   - build-essential/libpq-dev: Python deps / native extensions (and prism's C extension)
#   - curl: health/debug tooling
#   - openjdk: JavaParser/KotlinParser helper runtime
#   - ruby/ruby-dev: Ruby extractor runtime and the prism native gem
#   - php-cli: PHP extractor runtime (LANGUAGE-EXPANSION-01; run with -n, no php.ini)
#   - libzstd1: already in the base image; named here so the build takes Debian's fixed version
#     (CVE-2026-124851; OpenSSL links it, so the service loads it on every TLS connection). Owner
#     decision 2026-12-01: upgrade this one package rather than accept it until the base digest moves.
# These packages are not pinned: every build takes Debian's current, fixed versions (the image scan gate
# relies on it). CI builds with a layer cache, so it passes PVIZ_OS_PACKAGES_REFRESH: a new value changes the
# cache key of this step, and a cached layer can never keep packages Debian has since fixed. Since 2026-12-03
# the value is the UTC date (it was the commit, which rebuilt this layer and every layer after it on each
# push): the packages are at most a day old. The helper build stages above do not depend on it.
ARG PVIZ_OS_PACKAGES_REFRESH=none
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    libatomic1 \
    build-essential \
    libpq-dev \
    curl \
    openjdk-21-jre-headless \
    ruby \
    ruby-dev \
    php-cli \
    libzstd1 \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps first for better layer caching.
# Every package pinned by constraints.txt (the validated set).
COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

# Verified grammars (stage 1e). Left root-owned so the runtime user cannot
# add or replace grammars.
COPY --from=grammars_build /opt/pviz-grammars /opt/pviz-grammars

# Copy application source.
COPY . .

# ---------- engine runtime ----------
# The image must contain exactly one analyzer and one slicer (backend/pviz_engine).
RUN test ! -e /app/saas_analyzer && test ! -e /app/slicer && test ! -e /app/tools && test ! -e /opt/pviz \
    && test -f /app/pviz_engine/saas_analyzer/core/json_export.py && test -f /app/pviz_engine/slicer/pviz_slice.py

# The engine version: the digest of the engine sources, recorded before any helper build output lands
# in the tree (services/engine_identity.py).
RUN python -B -m services.engine_identity write-digest

# Helpers go to their analyzer-relative paths under pviz_engine/tools, where the
# engine's implicit discovery (and its build-identity check) finds them.
ARG REF_TOOLS=/app/pviz_engine/tools
COPY --from=engine_javaparser_build /src/tools/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar ${REF_TOOLS}/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar
COPY --from=engine_kotlinparser_build /src/tools/kotlinparser_cli/build/install/kotlinparser_cli ${REF_TOOLS}/kotlinparser_cli/build/install/kotlinparser_cli
COPY --from=engine_goextract_build /out/goextract ${REF_TOOLS}/goextract/goextract
COPY --from=engine_rustparser_build /src/tools/rustparser_cli/target/release/rustparser_cli ${REF_TOOLS}/rustparser_cli/target/release/rustparser_cli
COPY --from=engine_javaparser_build /out/javaparser_cli.txt /opt/pviz-ref/toolchains/
COPY --from=engine_kotlinparser_build /out/kotlinparser_cli.txt /opt/pviz-ref/toolchains/
COPY --from=engine_goextract_build /out/goextract.txt /opt/pviz-ref/toolchains/
COPY --from=engine_rustparser_build /out/rustparser_cli.txt /opt/pviz-ref/toolchains/
COPY --from=engine_csharpextract_build /out/csharpextract ${REF_TOOLS}/csharpextract/bin
COPY --from=engine_csharpextract_build /out/pviz-csharp-extract.txt /opt/pviz-ref/toolchains/
COPY --from=engine_phpextract_build /src/tools/phpextract/vendor ${REF_TOOLS}/phpextract/vendor

# Accuracy overhaul phase 1 (L2): the Rust std signature pack (analyzer/rust/std_pack.py DEFAULT_PACK_PATH).
COPY --from=rust_std_pack /out/rust-std.json.gz /opt/pviz-ref/packs/rust-std.json.gz
COPY --from=python_std_pack /out/python-std.json.gz /opt/pviz-ref/packs/python-std.json.gz
# Accuracy overhaul (2026-12-11): the TypeScript type-checker oracle's runtime (analyzer/ts/ts_oracle.py)
COPY --from=ts_oracle_runtime /out /opt/pviz-ref/ts-oracle
# License files that the licenses of bundled toolchains require to accompany them (NOTICE, section B)
COPY --from=ts_oracle_runtime /out/licenses/ /opt/pviz-ref/licenses/
COPY --from=engine_goextract_build /out/licenses/ /opt/pviz-ref/licenses/
COPY --from=engine_csharpextract_build /out/licenses/ /opt/pviz-ref/licenses/
COPY --from=engine_rustparser_build /out/licenses/ /opt/pviz-ref/licenses/
COPY --from=engine_javaparser_build /out/licenses/ /opt/pviz-ref/licenses/
COPY --from=engine_kotlinparser_build /out/licenses/ /opt/pviz-ref/licenses/
# The full texts of the licenses most of those notices refer to (Apache-2.0, LGPL-2.1), SPDX license-list-data v3.29.0
COPY licenses/ /opt/pviz-ref/licenses/texts/
RUN find /opt/pviz-ref/licenses -type d -exec chmod 0755 {} + && find /opt/pviz-ref/licenses -type f -exec chmod 0644 {} +

# Go standard-library source at the engine goextract's own GOROOT (standard-library
# symbols); no go binary ships.
COPY --from=engine_goextract_build /usr/local/go/src /usr/local/go/src
COPY --from=engine_goextract_build /usr/local/go/VERSION /usr/local/go/go.env /usr/local/go/

# prism 1.9.0, the version the engine's Ruby extractor was validated with,
# checksum-verified and installed into a private gem directory (GEM_HOME/GEM_PATH,
# set image-wide above and again around each run by services/analyzer_engine.py).
ARG PRISM_VERSION=1.9.0
ARG PRISM_GEM_SHA256=7b530c6a9f92c24300014919c9dcbc055bf4cdf51ec30aed099b06cd6674ef85
RUN cd /tmp \
    && gem fetch prism -v "${PRISM_VERSION}" --platform ruby \
    && echo "${PRISM_GEM_SHA256}  prism-${PRISM_VERSION}.gem" | sha256sum --check --strict \
    && gem install --local --no-document --install-dir /opt/pviz-ref/gems "./prism-${PRISM_VERSION}.gem" \
    && rm -f "prism-${PRISM_VERSION}.gem"

# Record the helpers' build identity, so `helper_build_identity check --strict`
# passes in the image.
RUN chmod 0755 ${REF_TOOLS}/goextract/goextract \
       ${REF_TOOLS}/rustparser_cli/target/release/rustparser_cli \
       ${REF_TOOLS}/kotlinparser_cli/build/install/kotlinparser_cli/bin/kotlinparser_cli \
       ${REF_TOOLS}/rubyextract/exe/pviz-ruby-extract \
       ${REF_TOOLS}/csharpextract/bin/pviz-csharp-extract \
    && python -m services.analyzer_engine record-helper-identity /opt/pviz-ref/toolchains

# Create non-root user and grant ownership of runtime files. The engine (code
# and helpers) stays root-owned, so the runtime user cannot replace an
# analyzer-relative helper.
RUN useradd -m appuser \
    && find /app -path /app/pviz_engine -prune -o -exec chown appuser:appuser {} +

USER appuser

# Fail the build unless the installed tree-sitter-language-pack matches the
# verified grammars and every grammar loads for the runtime user.
RUN python -m services.grammar_check verify

# Fail the build unless the engine is ready for the runtime user:
# helpers analyzer-relative and fresh, every language engine full, prism 1.9.0,
# Go stdlib source, grammars (services/analyzer_engine.py preflight).
RUN python -m services.analyzer_engine preflight

# The slicer must provide every public slice id's command
# (services/slicer_engine.py preflight).
RUN python -m services.slicer_engine preflight

# Release identity: the commit this image was built from (CI passes --build-arg GIT_SHA).
ARG GIT_SHA=unknown
LABEL org.opencontainers.image.source="https://github.com/mikebmac86/pviz_oss" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.title="pviz-backend"
ENV PVIZ_GIT_SHA=${GIT_SHA}

EXPOSE 8000

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]