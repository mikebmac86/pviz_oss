# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/dependency_map.py
"""Dependency map of an analysed repository (accuracy overhaul phase 1, layer L1).

What a repository DECLARES (manifests) and what its lock files RESOLVE (exact versions), per ecosystem and scope,
read as text -- no package manager, no build tool, no network and no code of the repository runs:

  cargo     Cargo.toml / Cargo.lock                 npm       package.json / package-lock.json / yarn.lock
  go        go.mod / go.sum                         pypi      requirements*.txt, pyproject.toml / poetry.lock, uv.lock,
  maven     pom.xml, build.gradle(.kts) / gradle.lockfile       Pipfile.lock
  gem       Gemfile / Gemfile.lock                  composer  composer.json / composer.lock
  nuget     *.csproj (PackageReference), packages.lock.json

The manifest readers are `analyzer.framework.manifests` (shared with framework detection); this module adds the
ecosystems and lock files it lacks and folds both into one deterministic map:

    {"schema": "dependency_map@v1",
     "ecosystems": {"cargo": {"scopes": {".": {"manifests": ["Cargo.toml"], "lock": "Cargo.lock",
                                               "direct": [{"name": "serde", "spec": "1", "locked": "1.0.210"}],
                                               "locked_total": 143}}}},
     "totals": {"scopes": 1, "direct": 1, "locked": 143}}

The map is evidence for later layers (library signature packs are fetched by name and locked version) and for
attributing a call to the package it reaches. It never decides a call's status by itself.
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
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from analyzer.framework.manifests import (
    PRUNE_DIRS,
    ManifestIndex,
    build_manifest_index,
    rel_posix,
    scope_of_file,
)

try:  # Python >= 3.11
    import tomllib as _toml
except Exception:  # pragma: no cover
    _toml = None  # type: ignore[assignment]

SCHEMA = "dependency_map@v1"
MAX_DIRECT_PER_SCOPE = 2000
MAX_FILE_BYTES = 8 * 1024 * 1024

# lock file name -> ecosystem
LOCK_NAMES = {
    "Cargo.lock": "cargo",
    "package-lock.json": "npm",
    "yarn.lock": "npm",
    "pnpm-lock.yaml": "npm",
    "go.sum": "go",
    "poetry.lock": "pypi",
    "uv.lock": "pypi",
    "Pipfile.lock": "pypi",
    "Gemfile.lock": "gem",
    "composer.lock": "composer",
    "packages.lock.json": "nuget",
    "gradle.lockfile": "maven",
}


def _read(path: Path) -> Optional[str]:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as _exc:
        swallowed("analyzer/dependency_map:_read", _exc)
        return None


def _json(path: Path) -> Optional[Any]:
    text = _read(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except Exception as _exc:
        swallowed("analyzer/dependency_map:_json", _exc, path=str(path))
        return None


def _toml_doc(path: Path) -> Optional[dict]:
    text = _read(path)
    if text is None or _toml is None:
        return None
    try:
        return _toml.loads(text)
    except Exception as _exc:
        swallowed("analyzer/dependency_map:_toml_doc", _exc)
        return None


# ---------------------------------------------------------------------------------------------------------------
# Lock readers: name -> sorted list of locked versions
# ---------------------------------------------------------------------------------------------------------------

def _add(out: Dict[str, set], name: Optional[str], version: Optional[str]) -> None:
    v = str(version or "").strip().lstrip("=").strip()
    if name and v:
        out.setdefault(str(name), set()).add(v)


def read_cargo_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    doc = _toml_doc(path) or {}
    for p in doc.get("package") or ():
        if isinstance(p, dict) and p.get("source"):  # a path / workspace member has no source: not a dependency
            _add(out, p.get("name"), p.get("version"))
    return out


def read_package_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    doc = _json(path)
    if not isinstance(doc, dict):
        return out
    for key, entry in (doc.get("packages") or {}).items():  # lockfileVersion 2 / 3
        if key and isinstance(entry, dict) and "node_modules/" in key and not entry.get("link"):
            _add(out, key.rsplit("node_modules/", 1)[-1], entry.get("version"))

    def walk(deps: Mapping[str, Any]) -> None:  # lockfileVersion 1 (and 2's compatibility tree)
        for name, entry in deps.items():
            if isinstance(entry, dict):
                _add(out, name, entry.get("version"))
                if isinstance(entry.get("dependencies"), dict):
                    walk(entry["dependencies"])
    if not out and isinstance(doc.get("dependencies"), dict):
        walk(doc["dependencies"])
    return out


_YARN_KEY = re.compile(r'^((?:@[^/@\s]+/)?[^@\s]+)@')
_YARN_VERSION = re.compile(r'^\s+version:?\s+"?([^"\s]+)"?\s*$')


def read_yarn_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    text = _read(path) or ""
    names: List[str] = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        if not line.startswith((" ", "\t")):
            names = []
            for part in line.rstrip().rstrip(":").split(","):
                m = _YARN_KEY.match(part.strip().strip('"'))
                if m:
                    names.append(m.group(1))
            continue
        m = _YARN_VERSION.match(line)
        if m and names:
            for n in names:
                _add(out, n, m.group(1))
            names = []
    return out


_PNPM_NEW = re.compile(r"^  '?/?((?:@[^/@\s']+/)?[^@/\s']+)@(\d[^:'\s()]*)")   # `name@1.2.3:` (lockfile v6 / v9)
_PNPM_OLD = re.compile(r"^  /((?:@[^/\s]+/)?[^/\s]+)/(\d[^:\s_(]*)")             # `/name/1.2.3:` (lockfile v5)


def read_pnpm_lock(path: Path) -> Dict[str, set]:
    """pnpm-lock.yaml: the `packages:` / `snapshots:` keys, read line by line (no YAML parser needed)."""
    out: Dict[str, set] = {}
    in_section = False
    for line in (_read(path) or "").splitlines():
        if line and not line.startswith(" "):
            in_section = line.rstrip(":") in ("packages", "snapshots")
            continue
        if not in_section:
            continue
        m = _PNPM_NEW.match(line) or _PNPM_OLD.match(line)
        if m:
            _add(out, m.group(1), m.group(2))
    return out


def read_go_sum(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    for line in (_read(path) or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].startswith("v"):
            _add(out, parts[0], parts[1][1:].split("/", 1)[0])
    return out


def read_toml_packages_lock(path: Path) -> Dict[str, set]:
    """poetry.lock / uv.lock: `[[package]] name = .. version = ..`."""
    out: Dict[str, set] = {}
    doc = _toml_doc(path) or {}
    for p in doc.get("package") or ():
        if isinstance(p, dict):
            src = p.get("source")
            if isinstance(src, dict) and src.get("editable"):
                continue
            _add(out, str(p.get("name") or "").lower().replace("_", "-"), p.get("version"))
    return out


def read_pipfile_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    doc = _json(path)
    if isinstance(doc, dict):
        for section in ("default", "develop"):
            for name, entry in (doc.get(section) or {}).items():
                if isinstance(entry, dict):
                    _add(out, str(name).lower().replace("_", "-"), str(entry.get("version") or "").lstrip("="))
    return out


_GEM_SPEC = re.compile(r"^    ([A-Za-z0-9_.\-]+) \(([^)]+)\)\s*$")


def read_gemfile_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    in_specs = False
    for line in (_read(path) or "").splitlines():
        if line.strip() == "specs:":
            in_specs = True
            continue
        if line and not line.startswith(" "):
            in_specs = False
        m = _GEM_SPEC.match(line) if in_specs else None
        if m:
            _add(out, m.group(1), m.group(2).split("-", 1)[0] if m.group(2)[:1].isdigit() else m.group(2))
    return out


def read_composer_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    doc = _json(path)
    if isinstance(doc, dict):
        for section in ("packages", "packages-dev"):
            for p in doc.get(section) or ():
                if isinstance(p, dict):
                    _add(out, p.get("name"), str(p.get("version") or "").lstrip("v"))
    return out


def read_nuget_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    doc = _json(path)
    if isinstance(doc, dict):
        for tfm in (doc.get("dependencies") or {}).values():
            for name, entry in (tfm or {}).items():
                if isinstance(entry, dict):
                    _add(out, name, entry.get("resolved"))
    return out


_GRADLE_LOCK = re.compile(r"^([^:#\s]+:[^:\s]+):([^=\s]+)=")


def read_gradle_lock(path: Path) -> Dict[str, set]:
    out: Dict[str, set] = {}
    for line in (_read(path) or "").splitlines():
        m = _GRADLE_LOCK.match(line)
        if m:
            _add(out, m.group(1), m.group(2))
    return out


_LOCK_READERS = {
    "Cargo.lock": read_cargo_lock,
    "package-lock.json": read_package_lock,
    "yarn.lock": read_yarn_lock,
    "pnpm-lock.yaml": read_pnpm_lock,
    "go.sum": read_go_sum,
    "poetry.lock": read_toml_packages_lock,
    "uv.lock": read_toml_packages_lock,
    "Pipfile.lock": read_pipfile_lock,
    "Gemfile.lock": read_gemfile_lock,
    "composer.lock": read_composer_lock,
    "packages.lock.json": read_nuget_lock,
    "gradle.lockfile": read_gradle_lock,
}


# ---------------------------------------------------------------------------------------------------------------
# Manifests the framework readers do not cover: composer.json (PHP), *.csproj / Directory.Packages.props (C#)
# ---------------------------------------------------------------------------------------------------------------

def read_composer_json(path: Path) -> List[Tuple[str, Optional[str], bool]]:
    doc = _json(path)
    out: List[Tuple[str, Optional[str], bool]] = []
    if isinstance(doc, dict):
        for section, dev in (("require", False), ("require-dev", True)):
            for name, spec in (doc.get(section) or {}).items():
                if "/" in str(name):  # `php`, `ext-json` are platform requirements, not packages
                    out.append((str(name), str(spec) if isinstance(spec, str) else None, dev))
    return out


def read_csproj(path: Path) -> List[Tuple[str, Optional[str], bool]]:
    text = _read(path)
    out: List[Tuple[str, Optional[str], bool]] = []
    if not text:
        return out
    try:
        root = ET.fromstring(text)
    except Exception:
        return out
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("PackageReference", "PackageVersion"):
            name = el.get("Include") or el.get("Update")
            if name:
                version = el.get("Version") or el.get("VersionOverride")
                if version is None:
                    child = next((c for c in el if c.tag.rsplit("}", 1)[-1] == "Version"), None)
                    version = child.text.strip() if child is not None and child.text else None
                out.append((name, version, False))
    return out


_EXTRA_MANIFESTS = {"composer.json": ("composer", read_composer_json), "Directory.Packages.props": ("nuget", read_csproj)}


# ---------------------------------------------------------------------------------------------------------------
# The map
# ---------------------------------------------------------------------------------------------------------------

_FULL_VERSION = re.compile(r"^v?\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]+)?$")


def build_dependency_map(scan_root: Path, manifests: Optional[ManifestIndex] = None,
                         names_out: Optional[Dict[str, set]] = None) -> Dict[str, Any]:
    """`names_out`, when given, receives every package name of each ecosystem (declared by a manifest or pinned by a lock,
    lower-cased, untruncated): what dependency_gate asks."""
    root = Path(scan_root)
    idx = manifests if manifests is not None else build_manifest_index(root)
    eco: Dict[str, Dict[str, Dict[str, Any]]] = {}

    def scope_entry(ecosystem: str, scope: str) -> Dict[str, Any]:
        return eco.setdefault(ecosystem, {}).setdefault(scope, {"manifests": [], "direct": {}, "lock": None, "locked": {}})

    for m in idx.manifests:
        e = scope_entry(m.ecosystem, m.scope)
        if m.file not in e["manifests"]:
            e["manifests"].append(m.file)
        for d in m.deps:
            ent = e["direct"].setdefault(d.coordinate, {"name": d.coordinate, "spec": d.version_spec or d.version, "locked": None})
            if d.version and not ent["spec"]:
                ent["spec"] = d.version
            if d.version and _FULL_VERSION.match(d.version):
                ent["pin"] = d.version.lstrip("v")  # the manifest itself states one exact x.y.z
    locks: List[Tuple[str, str, str, Dict[str, set]]] = []  # (ecosystem, scope, file, packages)
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = rel_posix(Path(dirpath), root)
        dirnames[:] = sorted(d for d in dirnames if d not in PRUNE_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
            if fn in LOCK_NAMES:
                pk = _LOCK_READERS[fn](Path(dirpath) / fn)
                if pk:
                    locks.append((LOCK_NAMES[fn], scope_of_file(rel), rel, pk))
            elif fn in _EXTRA_MANIFESTS or fn.endswith(".csproj"):
                ecosystem, reader = _EXTRA_MANIFESTS.get(fn) or ("nuget", read_csproj)
                e = scope_entry(ecosystem, scope_of_file(rel))
                e["manifests"].append(rel)
                for name, spec, _dev in reader(Path(dirpath) / fn):
                    e["direct"].setdefault(name, {"name": name, "spec": spec, "locked": None})
    # a lock file belongs to the scope that declares dependencies it resolves: its own directory, else the nearest
    # ancestor scope with a manifest of the ecosystem (a workspace root's lock covers its members)
    for ecosystem, lscope, lfile, packages in locks:
        scopes = eco.setdefault(ecosystem, {})
        target = lscope
        if target not in scopes:
            cur = PurePosixPath(lscope).parent
            while True:
                key = "." if cur.as_posix() in ("", ".") else cur.as_posix()
                if key in scopes:
                    target = key
                    break
                if key == ".":
                    break
                cur = cur.parent
        e = scope_entry(ecosystem, target)
        e["lock"] = lfile if e["lock"] is None else e["lock"]
        for name, versions in packages.items():
            e["locked"].setdefault(name, set()).update(versions)
    if names_out is not None:
        for ecosystem, scopes in eco.items():
            bucket = names_out.setdefault(ecosystem, set())
            for e in scopes.values():
                bucket.update(str(n).lower() for n in e["direct"])
                bucket.update(str(n).lower() for n in e["locked"])
    out_eco: Dict[str, Any] = {}
    totals = {"scopes": 0, "direct": 0, "locked": 0}
    for ecosystem in sorted(eco):
        scopes_out: Dict[str, Any] = {}
        scopes_in = eco[ecosystem]

        def effective_lock(scope: str) -> Tuple[Optional[str], Mapping[str, set]]:
            """The scope's own lock, else the nearest ancestor scope's (a workspace root's lock resolves its members)."""
            cur = scope
            while True:
                if scopes_in.get(cur, {}).get("lock"):
                    return cur, scopes_in[cur]["locked"]
                if cur == ".":
                    return None, {}
                parent = PurePosixPath(cur).parent.as_posix()
                cur = "." if parent in ("", ".") else parent
        for scope in sorted(scopes_in):
            e = scopes_in[scope]
            owner, locked = effective_lock(scope)
            direct = []
            for name in sorted(e["direct"]):
                d = dict(e["direct"][name])
                vs = sorted(locked.get(name) or ())
                pin = d.pop("pin", None)
                d["locked"] = vs[0] if len(vs) == 1 else (vs or pin)
                direct.append({k: v for k, v in d.items() if v is not None})
            direct = direct[:MAX_DIRECT_PER_SCOPE]
            own_total = sum(len(v) for v in e["locked"].values())
            scopes_out[scope] = {
                "manifests": sorted(e["manifests"]),
                "lock": scopes_in[owner]["lock"] if owner is not None else None,
                "direct": direct, "locked_total": own_total,
            }
            totals["scopes"] += 1
            totals["direct"] += len(direct)
            totals["locked"] += own_total
        out_eco[ecosystem] = {"scopes": scopes_out}
    return {"schema": SCHEMA, "ecosystems": out_eco, "totals": totals}


def write_dependency_map(scan_root: Path, out_path: Path, manifests: Optional[ManifestIndex] = None) -> Dict[str, Any]:
    data = build_dependency_map(scan_root, manifests)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    return data
