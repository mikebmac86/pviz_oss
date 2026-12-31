# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence that the image has exactly one analyzer and one slicer (P3). Run inside the backend image:
python collect_single_engine_evidence.py OUT.json. Static inventory of /app plus a runtime probe: analyze
the polyglot fixture and record where every loaded engine module came from, then run one slice and
record the subprocess cwd/argv. Offline; standard library + the application."""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, "/app")
APP = Path("/app")
ev = {}
ev["python_entry_points"] = {
    "analyzer_core_json_export": sorted(str(p.relative_to(APP)) for p in APP.rglob("json_export.py") if p.parent.name == "core"),
    "slicer_cli_pviz_slice": sorted(str(p.relative_to(APP)) for p in APP.rglob("pviz_slice.py")),
    "pviz_slicer_packages": sorted(str(p.relative_to(APP)) for p in APP.rglob("pviz_slicer") if p.is_dir()),
}
ev["absent_paths"] = {p: not Path(p).exists() for p in ("/app/saas_analyzer", "/app/slicer", "/app/tools", "/opt/pviz",
                                                         "/opt/pviz/bin")}
helpers = {}
for p in (APP / "pviz_engine" / "tools").rglob("*"):
    if p.is_file() and (os.access(p, os.X_OK) or p.suffix == ".jar") and p.stat().st_size > 100_000:
        helpers[str(p.relative_to(APP))] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
ev["helper_binaries"] = helpers
others = []
for name in ("goextract", "rustparser_cli", "kotlinparser_cli", "pviz-ruby-extract"):
    r = subprocess.run(["sh", "-c", f"find / -xdev -name '{name}' -type f 2>/dev/null"], capture_output=True, text=True)
    others += [x for x in r.stdout.split() if not x.startswith("/app/pviz_engine/")]
r = subprocess.run(["sh", "-c", "find / -xdev -name '*javaparser*.jar' -type f 2>/dev/null"], capture_output=True, text=True)
others += [x for x in r.stdout.split() if not x.startswith("/app/pviz_engine/")]
ev["helper_binaries_outside_engine"] = sorted(set(others))
ev["env_helper_overrides"] = {k: v for k, v in os.environ.items()
                              if k.startswith(("PVIZ_GOEXTRACT", "PVIZ_RUSTPARSER", "PVIZ_KOTLINPARSER", "PVIZ_RUBY",
                                               "PVIZ_JAVA")) or k in ("RUSTPARSER_CLI",)}
ev["env_engine_selection"] = {k: os.environ[k] for k in ("PVIZ_ANALYZER_ENGINE", "PVIZ_SLICER_ENGINE",
                                                         "PVIZ_ENGINE_CHANGE_APPROVED") if k in os.environ}
ev["env_gem"] = {k: os.environ.get(k) for k in ("GEM_HOME", "GEM_PATH")}
ev["path"] = os.environ.get("PATH")
import importlib.util
ev["importable_legacy_packages"] = {m: importlib.util.find_spec(m) is not None for m in ("saas_analyzer", "slicer")}
code_refs = []
pat = re.compile(r"from saas_analyzer|import saas_analyzer|backend/slicer\b|configured_engine|configured_slicer|"
                 r"LegacySliceId|ReferenceSliceId|slicerEngine")
for p in list(APP.glob("*.py")) + [p for d in ("api", "services", "workers", "schemas", "ai_wrapper", "scripts")
                                   for p in (APP / d).rglob("*.py")]:
    for m in pat.finditer(p.read_text(errors="replace")):
        code_refs.append(f"{p.relative_to(APP)}: {m.group(0)}")
ev["application_code_legacy_references"] = code_refs
from services.engine_identity import engine_identity
ev["engine_identity"] = engine_identity()
from services.slicer_engine import slicer_root
ev["slicer_root"] = str(slicer_root())
# Runtime probe: a real analysis; record the origin of every engine module loaded.
work = Path(tempfile.mkdtemp())
os.environ["PVIZ_WORK_DIR"] = str(work / "w")
repo = work / "repo"
shutil.copytree("/fixtures/polyglot-mini", repo)
from services.analyzer import run_pviz_analyzer
res = run_pviz_analyzer(repo_path=repo, job_id="evidence")
roots = {}
for name, mod in list(sys.modules.items()):
    f = getattr(mod, "__file__", None)
    if not f:
        continue
    top = name.split(".")[0]
    if top in ("analyzer", "analyzer_store", "core", "adapters", "i_o", "contracts", "diagnostics", "cli", "saas_analyzer"):
        roots.setdefault(top, set()).add(str(Path(f).resolve()).split("/saas_analyzer/")[0] + "/saas_analyzer/")
ev["runtime_engine_module_roots"] = {k: sorted(v) for k, v in roots.items()}
ev["runtime_saas_analyzer_package_loaded"] = "saas_analyzer" in sys.modules
ev["runtime_result"] = {"engine_version": res.engine_version, "side_files": sorted(res.side_files),
                        "health": json.loads(Path(res.standard_json).read_text()).get("meta", {}).get("analysis_health")}
from schemas.slices import SliceRequest
from services.slice_runner import run_slice_request
ex = run_slice_request(request=SliceRequest(bundleJobId="evidence", mode="nodes", slices=["node-summary"]),
                       bundle_path=Path(res.standard_json), output_dir=work / "slices", backend_root=APP)
ev["runtime_slice"] = {"argv_cli": ex[0]["argv"][1], "engine_version": ex[0]["engine_version"], "returncode": ex[0]["returncode"]}
Path(sys.argv[1]).write_text(json.dumps(ev, indent=2))
print(json.dumps({k: ev[k] for k in ("python_entry_points", "absent_paths", "helper_binaries_outside_engine",
                                     "env_engine_selection", "importable_legacy_packages",
                                     "application_code_legacy_references", "runtime_engine_module_roots",
                                     "runtime_saas_analyzer_package_loaded", "runtime_slice")}, indent=1))
