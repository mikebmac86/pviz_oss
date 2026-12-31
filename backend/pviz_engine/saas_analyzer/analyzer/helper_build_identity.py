# SPDX-License-Identifier: AGPL-3.0-only
"""
Build identity of the compiled native helpers (PVIZ-158, PASS-85).

goextract and rustparser_cli are compiled from source kept in this tree, and
their Linux and Windows build products live side by side (PVIZ-032, see
backend/tools/HELPER_PACKAGING.md). The Gradle-built JVM helpers
kotlinparser_cli (installDist launchers + lib/*.jar) and javaparser_cli (the
pviz-javaparser-cli-all fat jar) are tracked the same way (PVIZ-247). A file
timestamp cannot tell whether an artifact was built from the current source:
copies, checkouts and rebuilds all move mtimes. Freshness is therefore decided
by identity only:

  source digest   sha256 over the helper's build inputs (relative path and
                  content sha256 of every input file, sorted by path);
  artifact digest native binaries: sha256 of the artifact bytes. JVM helpers:
                  a content digest that ignores jar timestamps -- a jar is
                  digested by its entries (name + content sha256, sorted by
                  name); a Gradle installDist launcher by the launcher bytes,
                  the content digest of the helper's own jar and the bytes
                  of each third-party lib/*.jar (copies of pinned Maven
                  artifacts).

backend/tools/HELPER_BUILD_IDENTITY.json records, per artifact, the artifact
digest and the source digest it was built from. An artifact is

  fresh       its digest is recorded and the recorded source digest equals
              the current source digest;
  stale       its digest is recorded with a different (or unknown) source
              digest -- it is proven to come from other source;
  unrecorded  its digest is not recorded (e.g. a local developer build);
              nothing is proven either way.

Implicit analyzer-relative discovery never selects a stale artifact (the
helper resolvers skip it and say why). Explicit configuration/environment
overrides are operator choices and are not checked.

`python -m analyzer.helper_build_identity build [helper ...]` rebuilds the
helpers this host can build (both goextract platforms; rustparser_cli for the
host, and for Windows only when a Windows Rust target is installed; the two
Gradle helpers with `gradlew --offline` when a JVM is present) and records
their identity. `check` prints the verdict of every artifact on disk.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

MANIFEST_NAME = "HELPER_BUILD_IDENTITY.json"
MANIFEST_SCHEMA = "pviz.helper_build_identity/1"

VERDICT_FRESH = "fresh"
VERDICT_STALE = "stale"
VERDICT_UNRECORDED = "unrecorded"
VERDICT_NOT_TRACKED = "not_tracked"

PLATFORM_POSIX = "posix"
PLATFORM_WINDOWS = "windows"
PLATFORM_JVM = "jvm"


ARTIFACT_BINARY = "binary"
ARTIFACT_JAR = "jar"
ARTIFACT_GRADLE_INSTALL = "gradle_install"

_GRADLE_INPUTS = (
    "build.gradle", "settings.gradle", "gradle.properties", "gradle/wrapper/gradle-wrapper.properties", "src/**/*",
)


@dataclass(frozen=True)
class CompiledHelperSource:
    key: str
    # Tool directory relative to the analyzer backend root.
    tool_dir: str
    # Build inputs relative to tool_dir; a trailing "/**/*.ext" is a recursive glob and a
    # pattern with "*" and no "**" (goextract's "*.go") matches files directly in tool_dir.
    inputs: Tuple[str, ...]
    # How an artifact is digested (ARTIFACT_*).
    artifact_kind: str = ARTIFACT_BINARY
    # Artifacts relative to the backend root, for helpers that have no
    # helper_resolution.HELPER_SPECS entry (javaparser_cli).
    artifacts: Tuple[str, ...] = ()
    # ARTIFACT_GRADLE_INSTALL: file-name prefix of the jar built from inputs.
    own_jar_prefix: str = ""


COMPILED_HELPERS: Dict[str, CompiledHelperSource] = {
    "goextract": CompiledHelperSource("goextract", "tools/goextract", ("*.go", "go.mod", "go.sum")),
    "rustparser_cli": CompiledHelperSource(
        "rustparser_cli", "tools/rustparser_cli", ("Cargo.toml", "Cargo.lock", "src/**/*.rs")
    ),
    "kotlinparser_cli": CompiledHelperSource(
        "kotlinparser_cli", "tools/kotlinparser_cli", _GRADLE_INPUTS,
        artifact_kind=ARTIFACT_GRADLE_INSTALL, own_jar_prefix="kotlinparser_cli-",
    ),
    "javaparser_cli": CompiledHelperSource(
        "javaparser_cli", "tools/javaparser_cli", _GRADLE_INPUTS,
        artifact_kind=ARTIFACT_JAR, artifacts=("tools/javaparser_cli/build/libs/pviz-javaparser-cli-all.jar",),
    ),
    # Fork patch 0047: deterministic Release build; the identity is the compiled assembly (the
    # self-contained apphost next to it is the same for every build).
    "pviz-csharp-extract": CompiledHelperSource(
        "pviz-csharp-extract", "tools/csharpextract", ("csharpextract.csproj", "packages.lock.json", "Program.cs"),
        artifacts=("tools/csharpextract/bin/pviz-csharp-extract.dll",),
    ),
}

GRADLE_TASKS: Dict[str, str] = {"kotlinparser_cli": "installDist", "javaparser_cli": "fatJar"}


# Platforms whose artifact this tree ships prebuilt and keeps fresh: every
# Linux rebuild of goextract also cross-builds goextract.exe. rustparser_cli
# has no Windows Rust target on the Linux build host, so Windows hosts build
# it themselves; a checked-in rustparser_cli.exe is legacy and only ever
# selected when its identity is not proven stale.
# The Gradle helpers are JVM programs: installDist writes both launchers and
# the fat jar runs anywhere, so all of their artifacts are prebuilt.
PREBUILT_PLATFORMS: Dict[str, Tuple[str, ...]] = {
    "goextract": (PLATFORM_POSIX, PLATFORM_WINDOWS),
    "rustparser_cli": (PLATFORM_POSIX,),
    "kotlinparser_cli": (PLATFORM_POSIX, PLATFORM_WINDOWS),
    "javaparser_cli": (PLATFORM_JVM,),
    "pviz-csharp-extract": (PLATFORM_POSIX,),  # fork patch 0047
}


def artifact_platform(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".jar":
        return PLATFORM_JVM
    return PLATFORM_WINDOWS if suffix in (".exe", ".bat") else PLATFORM_POSIX


def _backend_root() -> Path:
    from analyzer.helper_resolution import analyzer_backend_root

    return analyzer_backend_root()


def manifest_path(backend_root: Optional[Path] = None) -> Path:
    return (backend_root if backend_root is not None else _backend_root()) / "tools" / MANIFEST_NAME


def _input_files(src: CompiledHelperSource, backend_root: Path) -> List[Path]:
    base = backend_root / src.tool_dir
    out: List[Path] = []
    for pattern in src.inputs:
        if "**" in pattern:
            head, _, tail = pattern.partition("/**/")
            out.extend(p for p in (base / head).rglob(tail) if p.is_file())
        elif "*" in pattern:
            out.extend(p for p in base.glob(pattern) if p.is_file())
        elif (base / pattern).is_file():
            out.append(base / pattern)
    return sorted(set(out), key=lambda p: p.relative_to(base).as_posix())


# The digest cache lives for one analysis run: clear_digest_cache() runs from
# helper_resolution.reset_executed_helpers(), which buckets.py calls at the
# start of every run, so each run hashes file content afresh. Inside a run
# the file stat only avoids rehashing the same file; the verdict is always a
# digest comparison.
_CACHE_LOCK = threading.Lock()
_FILE_DIGESTS: Dict[Tuple[str, int, int, int, int], str] = {}


def clear_digest_cache() -> None:
    with _CACHE_LOCK:
        _FILE_DIGESTS.clear()


def file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    with _CACHE_LOCK:
        hit = _FILE_DIGESTS.get(key)
    if hit is not None:
        return hit
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    digest = h.hexdigest()
    with _CACHE_LOCK:
        _FILE_DIGESTS[key] = digest
    return digest


def jar_content_digest(path: Path) -> str:
    """sha256 over a jar's file entries (name + content sha256, sorted by
    name). Entry timestamps and compression are ignored, so a rebuild of the
    same classes has the same digest. Cached per run like file_sha256."""
    st = path.stat()
    key = ("jar:" + str(path), st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    with _CACHE_LOCK:
        hit = _FILE_DIGESTS.get(key)
    if hit is not None:
        return hit
    h = hashlib.sha256()
    with zipfile.ZipFile(path) as zf:
        for info in sorted((i for i in zf.infolist() if not i.is_dir()), key=lambda i: i.filename):
            h.update(f"{info.filename}\0{hashlib.sha256(zf.read(info)).hexdigest()}\n".encode("utf-8"))
    digest = h.hexdigest()
    with _CACHE_LOCK:
        _FILE_DIGESTS[key] = digest
    return digest


def _gradle_install_digest(src: CompiledHelperSource, launcher: Path) -> str:
    lib = launcher.parent.parent / "lib"
    h = hashlib.sha256()
    h.update(f"bin/{launcher.name}\0{file_sha256(launcher)}\n".encode("utf-8"))
    jars = sorted(lib.glob("*.jar")) if lib.is_dir() else []
    for jar in jars:
        own = bool(src.own_jar_prefix) and jar.name.startswith(src.own_jar_prefix)
        digest = jar_content_digest(jar) if own else file_sha256(jar)
        h.update(f"lib/{jar.name}\0{'content:' if own else ''}{digest}\n".encode("utf-8"))
    return h.hexdigest()


def artifact_digest(key: str, path: Path) -> str:
    """The identity digest of one artifact (see the module docstring). For a
    native binary it is the file sha256 (the manifest `sha256`); for a JVM
    helper it is the manifest `content_digest`. Raises OSError/BadZipFile
    when the artifact cannot be read."""
    src = COMPILED_HELPERS[key]
    if src.artifact_kind == ARTIFACT_JAR:
        return jar_content_digest(path)
    if src.artifact_kind == ARTIFACT_GRADLE_INSTALL:
        return _gradle_install_digest(src, path)
    return file_sha256(path)


def _identity_field(key: str) -> str:
    return "sha256" if COMPILED_HELPERS[key].artifact_kind == ARTIFACT_BINARY else "content_digest"


def source_digest(key: str, backend_root: Optional[Path] = None) -> Optional[str]:
    """sha256 over the helper's build inputs, or None when it has none."""
    src = COMPILED_HELPERS.get(key)
    if src is None:
        return None
    root = backend_root if backend_root is not None else _backend_root()
    files = _input_files(src, root)
    if not files:
        return None
    base = root / src.tool_dir
    h = hashlib.sha256()
    for p in files:
        h.update(f"{p.relative_to(base).as_posix()}\0{file_sha256(p)}\n".encode("utf-8"))
    return h.hexdigest()


def load_manifest(backend_root: Optional[Path] = None) -> Dict[str, Any]:
    try:
        data = json.loads(manifest_path(backend_root).read_text(encoding="utf-8"))
    except (OSError, ValueError) as _exc:
        swallowed("analyzer/helper_build_identity:load_manifest", _exc)
        return {"schema": MANIFEST_SCHEMA, "artifacts": []}
    if not isinstance(data, dict) or not isinstance(data.get("artifacts"), list):
        return {"schema": MANIFEST_SCHEMA, "artifacts": []}
    return data


@dataclass(frozen=True)
class BuildIdentity:
    key: str
    path: Path
    verdict: str
    reason: str
    artifact_sha256: Optional[str] = None
    recorded_source_digest: Optional[str] = None
    current_source_digest: Optional[str] = None

    @property
    def stale(self) -> bool:
        return self.verdict == VERDICT_STALE


def artifact_identity(key: str, path: Path, backend_root: Optional[Path] = None) -> BuildIdentity:
    """Identity verdict of one artifact of a compiled helper."""
    if key not in COMPILED_HELPERS:
        return BuildIdentity(key, path, VERDICT_NOT_TRACKED, f"{key} has no tracked build inputs")
    root = backend_root if backend_root is not None else _backend_root()
    try:
        sha = artifact_digest(key, path)
    except (OSError, zipfile.BadZipFile) as exc:
        return BuildIdentity(key, path, VERDICT_UNRECORDED, f"cannot hash {path} ({type(exc).__name__})")
    current = source_digest(key, root)
    field = _identity_field(key)
    records = [
        r for r in load_manifest(root).get("artifacts", [])
        if isinstance(r, dict) and r.get("helper") == key and r.get(field) == sha
    ]
    if not records:
        return BuildIdentity(
            key, path, VERDICT_UNRECORDED,
            f"{path} (sha256 {sha[:12]}) has no recorded build identity", sha, None, current,
        )
    recorded = records[0].get("source_digest")
    if current is not None and recorded == current:
        return BuildIdentity(
            key, path, VERDICT_FRESH,
            f"{path} was built from the current {key} source (source digest {current[:12]})", sha, recorded, current,
        )
    built_from = f"source digest {recorded[:12]}" if isinstance(recorded, str) and recorded else "unknown source"
    note = records[0].get("note")
    return BuildIdentity(
        key, path, VERDICT_STALE,
        f"{path} is a stale {key} build: it was built from {built_from}, "
        f"not the current source (digest {(current or 'unavailable')[:12]})" + (f"; {note}" if note else ""),
        sha, recorded if isinstance(recorded, str) else None, current,
    )


# ---------------------------------------------------------------------------
# Build + record (operator tool; never called by the analyzer)
# ---------------------------------------------------------------------------


def _write_manifest(records: List[Dict[str, Any]], backend_root: Path) -> None:
    data = {
        "schema": MANIFEST_SCHEMA,
        "description": (
            "Build identity of compiled native helpers (PVIZ-158). Written by "
            "`python -m analyzer.helper_build_identity build`; see tools/HELPER_PACKAGING.md."
        ),
        "artifacts": sorted(records, key=lambda r: (r["helper"], r["platform"], r["path"])),
    }
    manifest_path(backend_root).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _record(key: str, platform: str, rel: str, toolchain: str, command: str, backend_root: Path) -> Dict[str, Any]:
    rec = {
        "helper": key,
        "platform": platform,
        "path": rel,
        "sha256": file_sha256(backend_root / rel),
        "source_digest": source_digest(key, backend_root),
        "toolchain": toolchain,
        "build_command": command,
    }
    if COMPILED_HELPERS[key].artifact_kind != ARTIFACT_BINARY:
        rec["content_digest"] = artifact_digest(key, backend_root / rel)
    return rec


def _run(cmd: List[str], cwd: Path, env: Optional[Dict[str, str]] = None) -> str:
    proc = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed in {cwd}:\n{proc.stdout}{proc.stderr}")
    return proc.stdout.strip()


def _rust_windows_target_installed() -> Optional[str]:
    try:
        sysroot = Path(_run(["rustc", "--print", "sysroot"], Path.cwd()))
    except (OSError, RuntimeError):
        return None
    for target in ("x86_64-pc-windows-gnu", "x86_64-pc-windows-msvc"):
        if (sysroot / "lib" / "rustlib" / target / "lib").is_dir():
            return target
    return None


def _java_version() -> str:
    proc = subprocess.run(["java", "-version"], capture_output=True, text=True)
    lines = (proc.stderr or proc.stdout).strip().splitlines()
    return lines[0] if lines else "java (unknown version)"


def _build_gradle_helpers(root: Path, kept: Dict[str, Dict[str, Any]], keys, log) -> None:
    host_is_windows = os.name == "nt"
    if shutil.which("java") is None:
        log("java not found: Gradle helpers not rebuilt")
        return
    jv = _java_version()
    for key in GRADLE_TASKS:
        if keys is not None and key not in keys:
            continue
        src = COMPILED_HELPERS[key]
        tdir = root / src.tool_dir
        wrapper = tdir / ("gradlew.bat" if host_is_windows else "gradlew")
        if not wrapper.is_file():
            log(f"{wrapper} not found: {key} not rebuilt")
            continue
        task = GRADLE_TASKS[key]
        gv = _run([str(wrapper), "--version", "--offline", "-q"], tdir).splitlines()
        gradle = next((ln.strip() for ln in gv if ln.strip().startswith("Gradle ")), "Gradle (unknown version)")
        _run([str(wrapper), task, "--offline", "-q"], tdir)
        if src.artifacts:
            rels = list(src.artifacts)
        else:
            from analyzer.helper_resolution import HELPER_SPECS

            spec = HELPER_SPECS[key]
            rels = [f"{spec.relative_dirs[0]}/{name}" for name in (spec.posix_name, spec.windows_name)]
        for rel in rels:
            if not (root / rel).is_file():
                continue
            kept[rel] = _record(
                key, artifact_platform(root / rel), rel, f"{gradle}; {jv}", f"./gradlew {task} --offline", root,
            )
            log(f"built {rel}")


def build_and_record(backend_root: Optional[Path] = None, log=print, keys=None) -> List[Dict[str, Any]]:
    """Rebuild what this host can build and record the identities. Records
    of artifacts that were not rebuilt are kept unchanged. `keys` limits the
    rebuild to those helpers (default: all)."""
    root = backend_root if backend_root is not None else _backend_root()
    kept = {r["path"]: r for r in load_manifest(root).get("artifacts", []) if isinstance(r, dict) and "path" in r}
    host_is_windows = os.name == "nt"

    def wanted(key: str) -> bool:
        return keys is None or key in keys

    go = shutil.which("go")
    if not wanted("goextract"):
        pass
    elif go:
        gdir = root / "tools/goextract"
        gv = _run([go, "version"], gdir)
        sources = sorted(p.name for p in gdir.glob("*.go"))      # one package main, several files
        for platform, goos, name in ((PLATFORM_POSIX, "linux", "goextract"), (PLATFORM_WINDOWS, "windows", "goextract.exe")):
            env = dict(os.environ, GOOS=goos, GOARCH="amd64")
            cmd = f"GOOS={goos} GOARCH=amd64 go build -o {name} *.go"
            _run([go, "build", "-o", name, *sources], gdir, env)
            rel = f"tools/goextract/{name}"
            kept[rel] = _record("goextract", platform, rel, gv, cmd, root)
            log(f"built {rel}")
    else:
        log("go not found: goextract not rebuilt")

    cargo = shutil.which("cargo")
    if not wanted("rustparser_cli"):
        pass
    elif cargo:
        rdir = root / "tools/rustparser_cli"
        rv = _run(["rustc", "--version"], rdir)
        _run([cargo, "build", "--release", "--offline"], rdir)
        name = "rustparser_cli.exe" if host_is_windows else "rustparser_cli"
        rel = f"tools/rustparser_cli/target/release/{name}"
        kept[rel] = _record(
            "rustparser_cli", PLATFORM_WINDOWS if host_is_windows else PLATFORM_POSIX, rel, rv,
            "cargo build --release --offline", root,
        )
        log(f"built {rel}")
        target = None if host_is_windows else _rust_windows_target_installed()
        if target:
            _run([cargo, "build", "--release", "--offline", "--target", target], rdir)
            built = rdir / "target" / target / "release" / "rustparser_cli.exe"
            dest = rdir / "target/release/rustparser_cli.exe"
            shutil.copy2(built, dest)
            rel = "tools/rustparser_cli/target/release/rustparser_cli.exe"
            kept[rel] = _record(
                "rustparser_cli", PLATFORM_WINDOWS, rel, f"{rv} --target {target}",
                f"cargo build --release --offline --target {target}", root,
            )
            log(f"built {rel}")
        elif not host_is_windows:
            log("no Windows Rust target installed: rustparser_cli.exe not rebuilt (its record, if any, is kept)")
    else:
        log("cargo not found: rustparser_cli not rebuilt")

    _build_gradle_helpers(root, kept, keys, log)

    records = list(kept.values())
    _write_manifest(records, root)
    return records


def check(backend_root: Optional[Path] = None) -> List[BuildIdentity]:
    from analyzer.helper_resolution import HELPER_SPECS

    root = backend_root if backend_root is not None else _backend_root()
    out = []
    for key, src in COMPILED_HELPERS.items():
        if src.artifacts:
            paths = [root / rel for rel in src.artifacts]
        else:
            spec = HELPER_SPECS[key]
            paths = [root / d / name for d in spec.relative_dirs for name in (spec.posix_name, spec.windows_name)]
        for p in paths:
            if p.is_file():
                out.append(artifact_identity(key, p, root))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "check"
    if cmd == "build":
        keys = [a for a in args[1:] if not a.startswith("-")]
        unknown = [k for k in keys if k not in COMPILED_HELPERS]
        if unknown:
            print(f"unknown helper(s): {', '.join(unknown)}; known: {', '.join(COMPILED_HELPERS)}", file=sys.stderr)
            return 2
        build_and_record(keys=keys or None)
    elif cmd != "check":
        print("usage: python -m analyzer.helper_build_identity [check [--strict]|build [helper ...]]", file=sys.stderr)
        return 2
    results = check()
    failing = False
    for r in results:
        prebuilt = artifact_platform(r.path) in PREBUILT_PLATFORMS.get(r.key, ())
        failing = failing or (prebuilt and r.verdict != VERDICT_FRESH)
        print(f"{r.verdict:10s} {r.key:15s} {'prebuilt' if prebuilt else 'host-built':10s} {r.path}")
    # --strict: every artifact of a prebuilt platform must be fresh.
    return 1 if "--strict" in args and failing else 0


if __name__ == "__main__":
    sys.exit(main())
