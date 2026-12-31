# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/manifests.py
"""
Read-only manifest readers for framework detection (FW-02, pass F01).

Readers (stdlib only, no network, no build tool invocation):

  go     go.mod (require lines / blocks), vendor/modules.txt (vendored copies)
  npm    package.json (dependencies, dev/peer/optional; workspaces; main/bin)
  cargo  Cargo.toml (all dependency tables incl. target/workspace tables,
         `package =` renames; [package] / [[bin]] / [lib] targets; workspace
         members)
  maven  pom.xml (dependencies, dependencyManagement, parent, build plugins),
         build.gradle(.kts) (string coordinates in dependency configurations,
         plugin ids incl. `kotlin("jvm")`), settings.gradle(.kts) (includes)
  gem    Gemfile (`gem "name", "spec"`)
  pypi   requirements*.txt, pyproject.toml ([project] / poetry dependencies)

A manifest's directory is a detection scope (repo-relative POSIX, "." for
the root). `version` is set only when the manifest states an exact version
literally (`v1.9.1`, `"2.15.3"`, `==3.0.3`); any range / property placeholder
is kept as `version_spec` only.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

try:  # Python >= 3.11
    import tomllib as _toml
except Exception:  # pragma: no cover - the tooling venv is 3.12
    _toml = None  # type: ignore[assignment]

# Directories never searched for manifests / never import evidence.
PRUNE_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "vendor", "target", "build", "dist", "out",
    ".gradle", ".idea", ".venv", "venv", "env", "__pycache__", ".pviz", ".tox", ".mypy_cache",
    "third_party", "bower_components", ".next", ".nuxt", ".svelte-kit",
})
VENDORED_SEGMENTS = frozenset({"vendor", "node_modules", "third_party", "bower_components"})

MANIFEST_NAMES = {
    "go.mod": "go",
    "package.json": "npm",
    "Cargo.toml": "cargo",
    "pom.xml": "maven",
    "build.gradle": "maven",
    "build.gradle.kts": "maven",
    "settings.gradle": "maven",
    "settings.gradle.kts": "maven",
    "Gemfile": "gem",
    "pyproject.toml": "pypi",
}
_REQUIREMENTS = re.compile(r"^requirements([-_.][\w.-]+)?\.txt$")

LANGUAGE_ECOSYSTEM = {
    "go": "go",
    "typescript_javascript": "npm",
    "rust": "cargo",
    "java": "maven",
    "kotlin": "maven",
    "ruby": "gem",
    "python": "pypi",
}


@dataclass(frozen=True)
class ManifestDep:
    ecosystem: str
    scope: str
    file: str
    coordinate: str
    version: Optional[str] = None
    version_spec: Optional[str] = None


@dataclass
class Manifest:
    ecosystem: str
    file: str
    scope: str
    deps: List[ManifestDep] = field(default_factory=list)
    workspace_root: bool = False
    workspace_members: List[str] = field(default_factory=list)
    # npm: {"main": "...", "bin": {name: path}}; cargo: targets
    entries: Dict[str, object] = field(default_factory=dict)
    module: Optional[str] = None  # go.mod module path


def rel_posix(path: Path, root: Path) -> str:
    try:
        rel = path.resolve().relative_to(root.resolve())
    except Exception:
        rel = Path(os.path.relpath(str(path), str(root)))
    s = rel.as_posix()
    return "." if s in ("", ".") else s


def scope_of_file(rel_file: str) -> str:
    parent = PurePosixPath(rel_file).parent.as_posix()
    return "." if parent in ("", ".") else parent


def is_vendored(rel_file: str) -> bool:
    return any(seg in VENDORED_SEGMENTS for seg in PurePosixPath(rel_file).parts[:-1])


_LITERAL_SEMVER = re.compile(r"^v?\d+(\.\d+){0,3}([-+][0-9A-Za-z.+-]+)?$")


def _literal_version(spec: Optional[str], *, strip_eq: bool = False) -> Optional[str]:
    if not spec:
        return None
    s = spec.strip()
    if strip_eq:
        if s.startswith("=="):
            s = s[2:].strip()
        elif s.startswith("=") and not s.startswith("=="):
            s = s[1:].strip()
        else:
            return None
    if _LITERAL_SEMVER.match(s):
        return s[1:] if s.startswith("v") else s
    return None


def _read(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as _exc:
        swallowed("analyzer/framework/manifests:_read", _exc)
        return None


# ------------------------------------------------------------------ readers

_GO_REQ_LINE = re.compile(r"^\s*([^\s()]+)\s+(v[^\s/]+)")


def read_go_mod(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("go", rel, scope)
    text = _read(path) or ""
    in_block = False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].rstrip()
        s = line.strip()
        if not s:
            continue
        if s.startswith("module "):
            m.module = s.split(None, 1)[1].strip().strip('"')
            continue
        if s.startswith("require ("):
            in_block = True
            continue
        if in_block and s == ")":
            in_block = False
            continue
        body = None
        if in_block:
            body = s
        elif s.startswith("require "):
            body = s[len("require "):].strip()
        if body:
            g = _GO_REQ_LINE.match(body)
            if g:
                m.deps.append(ManifestDep("go", scope, rel, g.group(1), _literal_version(g.group(2)), g.group(2)))
    return m


def read_vendor_modules(path: Path) -> List[str]:
    out: List[str] = []
    for raw in (_read(path) or "").splitlines():
        if raw.startswith("# ") and not raw.startswith("# explicit"):
            parts = raw[2:].split()
            if parts and "." in parts[0].split("/")[0]:
                out.append(parts[0])
    return sorted(set(out))


_NPM_DEP_TABLES = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")


def read_package_json(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("npm", rel, scope)
    try:
        data = json.loads(_read(path) or "{}")
    except Exception as _exc:
        swallowed("analyzer/framework/manifests:read_package_json", _exc)
        return m
    if not isinstance(data, dict):
        return m
    for table in _NPM_DEP_TABLES:
        deps = data.get(table)
        if isinstance(deps, dict):
            for name in sorted(deps):
                spec = deps[name] if isinstance(deps[name], str) else None
                m.deps.append(ManifestDep("npm", scope, rel, str(name), _literal_version(spec), spec))
    ws = data.get("workspaces")
    if isinstance(ws, dict):
        ws = ws.get("packages")
    if isinstance(ws, list):
        m.workspace_root = True
        m.workspace_members = sorted(str(w) for w in ws if isinstance(w, str))
    if isinstance(data.get("main"), str):
        m.entries["main"] = data["main"]
    bin_ = data.get("bin")
    if isinstance(bin_, str):
        name = str(data.get("name") or PurePosixPath(scope).name or "bin")
        m.entries["bin"] = {name.rsplit("/", 1)[-1]: bin_}
    elif isinstance(bin_, dict):
        m.entries["bin"] = {str(k): str(v) for k, v in sorted(bin_.items()) if isinstance(v, str)}
    return m


def _cargo_dep_tables(data: dict) -> Iterable[dict]:
    for key in ("dependencies", "dev-dependencies", "build-dependencies"):
        t = data.get(key)
        if isinstance(t, dict):
            yield t
    targets = data.get("target")
    if isinstance(targets, dict):
        for tdata in targets.values():
            if isinstance(tdata, dict):
                yield from _cargo_dep_tables(tdata)
    ws = data.get("workspace")
    if isinstance(ws, dict) and isinstance(ws.get("dependencies"), dict):
        yield ws["dependencies"]


def read_cargo_toml(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("cargo", rel, scope)
    if _toml is None:
        return m
    try:
        data = _toml.loads(_read(path) or "")
    except Exception as _exc:
        swallowed("analyzer/framework/manifests:read_cargo_toml", _exc)
        return m
    for table in _cargo_dep_tables(data):
        for name in sorted(table):
            spec_v = table[name]
            crate = str(name)
            spec: Optional[str] = None
            if isinstance(spec_v, str):
                spec = spec_v
            elif isinstance(spec_v, dict):
                if isinstance(spec_v.get("package"), str):
                    crate = spec_v["package"]
                if isinstance(spec_v.get("version"), str):
                    spec = spec_v["version"]
            literal = spec[1:] if spec and spec.startswith("=") and _literal_version(spec[1:]) else None
            m.deps.append(ManifestDep("cargo", scope, rel, crate, literal, spec))
    ws = data.get("workspace")
    if isinstance(ws, dict):
        m.workspace_root = True
        m.workspace_members = sorted(str(x) for x in ws.get("members") or () if isinstance(x, str))
    pkg = data.get("package")
    if isinstance(pkg, dict):
        bins = []
        for b in data.get("bin") or ():
            if isinstance(b, dict) and isinstance(b.get("path"), str):
                bins.append(b["path"])
            elif isinstance(b, dict) and isinstance(b.get("name"), str):
                bins.append(f"src/bin/{b['name']}.rs")
        lib = data.get("lib")
        m.entries = {
            "package": str(pkg.get("name") or ""),
            "bins": sorted(set(bins)),
            "autobins": pkg.get("autobins", True) is not False,
            "lib": (lib.get("path") if isinstance(lib, dict) and isinstance(lib.get("path"), str) else "src/lib.rs"),
        }
    return m


def _xml_strip(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def read_pom(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("maven", rel, scope)
    try:
        root = ET.fromstring(_read(path) or "")
    except Exception:
        return m

    def child_text(el, name: str) -> Optional[str]:
        for c in el:
            if _xml_strip(c.tag) == name:
                return (c.text or "").strip() or None
        return None

    for el in root.iter():
        tag = _xml_strip(el.tag)
        if tag not in ("dependency", "parent", "plugin"):
            continue
        g, a = child_text(el, "groupId"), child_text(el, "artifactId")
        if not a:
            continue
        if not g and tag == "plugin":
            g = "org.apache.maven.plugins"
        if not g:
            continue
        v = child_text(el, "version")
        m.deps.append(ManifestDep("maven", scope, rel, f"{g}:{a}", None if (v or "").find("${") >= 0 else _literal_version(v), v))
    if any(_xml_strip(c.tag) == "modules" for c in root):
        m.workspace_root = True
    return m


_GRADLE_COORD = re.compile(
    r"""\b(?:implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly|testCompileOnly|
         androidTestImplementation|debugImplementation|kapt|ksp|annotationProcessor|developmentOnly|
         compile|testCompile|classpath|platform|enforcedPlatform)\s*\(?\s*(?:platform\s*\(\s*)?
         ["']([A-Za-z0-9_.\-]+):([A-Za-z0-9_.\-]+)(?::([^"']+))?["']""",
    re.X,
)
_GRADLE_PLUGIN_ID = re.compile(r"""\bid\s*\(?\s*["']([A-Za-z0-9_.\-]+)["']""")
_GRADLE_APPLY = re.compile(r"""\bapply\s+plugin\s*:\s*["']([A-Za-z0-9_.\-]+)["']""")
_GRADLE_KOTLIN_PLUGIN = re.compile(r"""\bkotlin\s*\(\s*["']([A-Za-z0-9_.\-]+)["']\s*\)""")
_GRADLE_INCLUDE = re.compile(r"""["']:?([A-Za-z0-9_.\-:]+)["']""")


def _strip_c_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"(?m)//[^\n]*", "", text)


def read_gradle(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("maven", rel, scope)
    text = _strip_c_comments(_read(path) or "")
    if PurePosixPath(rel).name.startswith("settings.gradle"):
        m.workspace_root = True
        for line in text.splitlines():
            if re.match(r"\s*include\b", line):
                for g in _GRADLE_INCLUDE.finditer(line.split("include", 1)[1]):
                    m.workspace_members.append(g.group(1).strip(":").replace(":", "/"))
        m.workspace_members = sorted(set(m.workspace_members))
    for g in _GRADLE_COORD.finditer(text):
        v = g.group(3)
        literal = None if (v and "$" in v) else _literal_version(v)
        m.deps.append(ManifestDep("maven", scope, rel, f"{g.group(1)}:{g.group(2)}", literal, v))
    for rx in (_GRADLE_PLUGIN_ID, _GRADLE_APPLY):
        for g in rx.finditer(text):
            m.deps.append(ManifestDep("maven", scope, rel, f"plugin:{g.group(1)}"))
    for g in _GRADLE_KOTLIN_PLUGIN.finditer(text):
        m.deps.append(ManifestDep("maven", scope, rel, f"plugin:org.jetbrains.kotlin.{g.group(1)}"))
    return m


_GEM = re.compile(r"""^\s*gem\s+["']([A-Za-z0-9_.\-]+)["'](?:\s*,\s*["']([^"']+)["'])?""")


def read_gemfile(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("gem", rel, scope)
    for line in (_read(path) or "").splitlines():
        g = _GEM.match(line.split("#", 1)[0])
        if g:
            spec = g.group(2)
            m.deps.append(ManifestDep("gem", scope, rel, g.group(1), _literal_version(spec), spec))
    return m


_PEP508 = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9_.\-]*)\s*(\[[^\]]*\])?\s*(.*)$")


def _pep508(spec: str, scope: str, rel: str) -> Optional[ManifestDep]:
    g = _PEP508.match(spec.split(";", 1)[0])
    if not g:
        return None
    name = g.group(1).lower().replace("_", "-")
    rest = (g.group(3) or "").strip() or None
    return ManifestDep("pypi", scope, rel, name, _literal_version(rest, strip_eq=True), rest)


def read_requirements(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("pypi", rel, scope)
    for line in (_read(path) or "").splitlines():
        s = line.split("#", 1)[0].strip()
        if not s or s.startswith("-") or "://" in s:
            continue
        d = _pep508(s, scope, rel)
        if d:
            m.deps.append(d)
    return m


def read_pyproject(path: Path, rel: str, scope: str) -> Manifest:
    m = Manifest("pypi", rel, scope)
    if _toml is None:
        return m
    try:
        data = _toml.loads(_read(path) or "")
    except Exception as _exc:
        swallowed("analyzer/framework/manifests:read_pyproject", _exc)
        return m
    proj = data.get("project") if isinstance(data.get("project"), dict) else {}
    specs: List[str] = [s for s in proj.get("dependencies") or () if isinstance(s, str)]
    for group in (proj.get("optional-dependencies") or {}).values():
        specs.extend(s for s in group or () if isinstance(s, str))
    # PEP 735 `[dependency-groups]` (uv / pip): lists of requirement strings (and `{include-group = ..}` tables)
    for group in (data.get("dependency-groups") or {}).values() if isinstance(data.get("dependency-groups"), dict) else ():
        specs.extend(s for s in group or () if isinstance(s, str))
    for s in specs:
        d = _pep508(s, scope, rel)
        if d:
            m.deps.append(d)
    poetry = ((data.get("tool") or {}).get("poetry") or {}) if isinstance(data.get("tool"), dict) else {}
    for table in ("dependencies", "dev-dependencies"):
        t = poetry.get(table) if isinstance(poetry, dict) else None
        if isinstance(t, dict):
            for name in sorted(t):
                if name.lower() == "python":
                    continue
                v = t[name] if isinstance(t[name], str) else None
                m.deps.append(ManifestDep("pypi", scope, rel, name.lower().replace("_", "-"), None, v))
    return m


def read_manifest(path: Path, rel: str) -> Optional[Manifest]:
    name = PurePosixPath(rel).name
    scope = scope_of_file(rel)
    if name == "go.mod":
        return read_go_mod(path, rel, scope)
    if name == "package.json":
        return read_package_json(path, rel, scope)
    if name == "Cargo.toml":
        return read_cargo_toml(path, rel, scope)
    if name == "pom.xml":
        return read_pom(path, rel, scope)
    if name in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        return read_gradle(path, rel, scope)
    if name == "Gemfile":
        return read_gemfile(path, rel, scope)
    if name == "pyproject.toml":
        return read_pyproject(path, rel, scope)
    if _REQUIREMENTS.match(name):
        return read_requirements(path, rel, scope)
    return None


@dataclass
class ManifestIndex:
    """Every manifest under a scan root, grouped by ecosystem and scope."""

    root: Path
    manifests: List[Manifest] = field(default_factory=list)
    vendored_go_modules: Dict[str, List[str]] = field(default_factory=dict)  # scope -> modules

    def for_ecosystem(self, eco: str) -> List[Manifest]:
        return [m for m in self.manifests if m.ecosystem == eco]

    def scopes(self, eco: str) -> List[str]:
        return sorted({m.scope for m in self.for_ecosystem(eco)})

    def scope_for(self, eco: str, rel_file: str) -> Optional[str]:
        """Nearest ancestor directory of `rel_file` holding a manifest of
        `eco` (the file's own directory first)."""
        scopes = set(self.scopes(eco))
        cur = PurePosixPath(rel_file).parent
        while True:
            key = "." if cur.as_posix() in ("", ".") else cur.as_posix()
            if key in scopes:
                return key
            if key == ".":
                return None
            cur = cur.parent

    def visible_deps(self, eco: str, scope: str) -> List[ManifestDep]:
        """The scope's own manifest dependencies plus those of ancestor
        workspace-root manifests of the same ecosystem (npm workspaces /
        Cargo workspace / Maven aggregator / settings.gradle root)."""
        out: List[ManifestDep] = []
        for m in self.for_ecosystem(eco):
            if m.scope == scope:
                out.extend(m.deps)
            elif m.workspace_root and _is_ancestor(m.scope, scope):
                out.extend(m.deps)
        return out


def _is_ancestor(anc: str, scope: str) -> bool:
    if anc == ".":
        return scope != "."
    return scope.startswith(anc + "/")


def build_manifest_index(scan_root: Path) -> ManifestIndex:
    root = Path(scan_root)
    idx = ManifestIndex(root=root)
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = rel_posix(Path(dirpath), root)
        if "vendor" in dirnames and (Path(dirpath) / "vendor" / "modules.txt").is_file():
            mods = read_vendor_modules(Path(dirpath) / "vendor" / "modules.txt")
            if mods:
                idx.vendored_go_modules[rel_dir] = mods
        dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            if fn in MANIFEST_NAMES or _REQUIREMENTS.match(fn):
                rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
                man = read_manifest(Path(dirpath) / fn, rel)
                if man is not None:
                    idx.manifests.append(man)
    idx.manifests.sort(key=lambda m: (m.ecosystem, m.scope, m.file))
    return idx
