# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: the Kotlin side of the JVM adapters and the generated-component / config-file parts.

analyzer/framework/jvm_runtime_hooks.py (Kotlin lifecycle contracts, Compose effects, AndroidManifest.xml),
analyzer/framework/compose.py (`@Composable` components), analyzer/framework/jvm_persistence.py (Hilt and
Dagger generated components, JavaFX FXML handlers, Kotlin JPA entities and Spring Data repositories) and
analyzer/framework/idl.py (generated-file declarations and `generated_absent` rows).

One inline multi-module Gradle build, analyzed once:

  app/      Android + Hilt + Jetpack Compose (Kotlin): Activity / Service / BroadcastReceiver / Application /
            ViewModel lifecycle methods, manifest components (launcher activity, receiver intent filter, a
            class that does not exist), `@HiltAndroidApp` / `@AndroidEntryPoint` whose generated base classes
            are not in the tree, `@Composable` functions and `LaunchedEffect` / `DisposableEffect` lambdas.
  core/     Dagger (Java): a `@Component` whose generated `Dagger<T>` implementation is checked in, and one
            whose implementation is absent; Kotlin JPA entities (primary-constructor properties) and a Kotlin
            Spring Data repository.
  desktop/  JavaFX (Java): `Application` lifecycle, FXML `fx:controller` + `on*="#handler"` attributes
            (unique, overloaded, missing, expression) and an FXML naming an unknown controller.

Look-alikes that must stay silent: a local `Activity` base class, a local `Composable` annotation, a local
`LaunchedEffect` function.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
A = "app/src/main/java/com/acme/app/"
MANIFEST = "app/src/main/AndroidManifest.xml"
CJ = "core/src/main/java/core/"
CK = "core/src/main/kotlin/core/"
DJ = "desktop/src/main/java/desktop/"
FXML = "desktop/src/main/resources/desktop/main.fxml"
FXML_UNKNOWN = "desktop/src/main/resources/desktop/other.fxml"

FILES = {
    "settings.gradle.kts": "rootProject.name = \"acme\"\ninclude(\":app\", \":core\", \":desktop\")\n",
    "app/build.gradle.kts":
        "plugins {\n    id(\"com.android.application\")\n    kotlin(\"android\")\n"
        "    id(\"com.google.dagger.hilt.android\")\n}\n\n"
        "android {\n    namespace = \"com.acme.app\"\n}\n\n"
        "dependencies {\n"
        "    implementation(\"androidx.appcompat:appcompat:1.6.1\")\n"
        "    implementation(\"androidx.compose.runtime:runtime:1.6.0\")\n"
        "    implementation(\"com.google.dagger:hilt-android:2.50\")\n"
        "}\n",
    MANIFEST:
        "<?xml version=\"1.0\" encoding=\"utf-8\"?>\n"
        "<manifest xmlns:android=\"http://schemas.android.com/apk/res/android\">\n"
        "  <application android:name=\".ShopApp\">\n"
        "    <activity android:name=\".MainActivity\" android:exported=\"true\">\n"
        "      <intent-filter>\n"
        "        <action android:name=\"android.intent.action.MAIN\"/>\n"
        "        <category android:name=\"android.intent.category.LAUNCHER\"/>\n"
        "      </intent-filter>\n"
        "    </activity>\n"
        "    <activity android:name=\".MissingActivity\"/>\n"
        "    <service android:name=\"com.acme.app.SyncService\"/>\n"
        "    <receiver android:name=\".BootReceiver\">\n"
        "      <intent-filter>\n"
        "        <action android:name=\"android.intent.action.BOOT_COMPLETED\"/>\n"
        "      </intent-filter>\n"
        "    </receiver>\n"
        "  </application>\n"
        "</manifest>\n",
    A + "ShopApp.kt":
        "package com.acme.app\n\nimport android.app.Application\nimport dagger.hilt.android.HiltAndroidApp\n\n"
        "@HiltAndroidApp\nclass ShopApp : Application() {\n"
        "    override fun onCreate() {\n    }\n}\n",
    A + "MainActivity.kt":
        "package com.acme.app\n\nimport android.os.Bundle\nimport androidx.activity.ComponentActivity\n"
        "import dagger.hilt.android.AndroidEntryPoint\n\n"
        "@AndroidEntryPoint\nclass MainActivity : ComponentActivity() {\n"
        "    override fun onCreate(savedInstanceState: Bundle?) {\n    }\n\n"
        "    override fun onResume() {\n    }\n\n"
        "    fun helper() {\n    }\n}\n",
    A + "SyncService.kt":
        "package com.acme.app\n\nimport android.app.Service\nimport android.content.Intent\nimport android.os.IBinder\n\n"
        "class SyncService : Service() {\n"
        "    override fun onBind(intent: Intent?): IBinder? = null\n}\n",
    A + "BootReceiver.kt":
        "package com.acme.app\n\nimport android.content.BroadcastReceiver\nimport android.content.Context\n"
        "import android.content.Intent\n\n"
        "class BootReceiver : BroadcastReceiver() {\n"
        "    override fun onReceive(context: Context, intent: Intent) {\n    }\n}\n",
    A + "CartViewModel.kt":
        "package com.acme.app\n\nimport androidx.lifecycle.ViewModel\n\n"
        "class CartViewModel : ViewModel() {\n"
        "    override fun onCleared() {\n    }\n}\n",
    # look-alike: a local base class named Activity
    A + "fake/Activity.kt": "package com.acme.app.fake\n\nopen class Activity\n",
    A + "fake/FakeScreen.kt":
        "package com.acme.app.fake\n\nclass FakeScreen : Activity() {\n"
        "    fun onCreate() {\n    }\n\n    fun onResume() {\n    }\n}\n",
    A + "Screens.kt":
        "package com.acme.app\n\n"
        "import androidx.compose.runtime.Composable\nimport androidx.compose.runtime.DisposableEffect\n"
        "import androidx.compose.runtime.LaunchedEffect\n\n"
        "@Composable\nfun CartScreen(id: String) {\n"
        "    LaunchedEffect(id) {\n        load()\n    }\n"
        "    DisposableEffect(id) {\n        onDispose { }\n    }\n"
        "    Badge()\n}\n\n"
        "@Composable\nfun Badge() {\n}\n\n"
        "fun load() {\n}\n",
    # look-alikes: a local Composable annotation and a local LaunchedEffect function
    A + "fake/Local.kt":
        "package com.acme.app.fake\n\n"
        "annotation class Composable\n\n"
        "fun LaunchedEffect(key: Any, block: () -> Unit) {\n    block()\n}\n\n"
        "@Composable\nfun NotUi() {\n"
        "    LaunchedEffect(1) {\n    }\n}\n",
    # ---- core: Dagger (Java), JPA + Spring Data (Kotlin)
    "core/build.gradle":
        "plugins {\n    id 'java'\n    id 'org.jetbrains.kotlin.jvm'\n}\n\n"
        "dependencies {\n"
        "    implementation 'com.google.dagger:dagger:2.50'\n"
        "    implementation 'jakarta.persistence:jakarta.persistence-api:3.1.0'\n"
        "    implementation 'org.springframework.data:spring-data-commons:3.2.0'\n"
        "}\n",
    CJ + "Engine.java": "package core;\n\npublic class Engine {\n}\n",
    CJ + "AppComponent.java":
        "package core;\n\nimport dagger.Component;\n\n"
        "@Component\npublic interface AppComponent {\n    Engine engine();\n}\n",
    CJ + "DaggerAppComponent.java":
        "package core;\n\nimport javax.annotation.processing.Generated;\n\n"
        "@Generated(\"dagger.internal.codegen.ComponentProcessor\")\n"
        "public final class DaggerAppComponent implements AppComponent {\n"
        "    @Override\n    public Engine engine() {\n        return new Engine();\n    }\n}\n",
    CJ + "TestComponent.java":
        "package core;\n\nimport dagger.Component;\n\n"
        "@Component\npublic interface TestComponent {\n    Engine engine();\n}\n",
    CK + "Parcel.kt":
        "package core\n\n"
        "import jakarta.persistence.Entity\nimport jakarta.persistence.Id\nimport jakarta.persistence.ManyToOne\n"
        "import jakarta.persistence.Table\n\n"
        "@Entity\n@Table(name = \"parcels\")\n"
        "class Parcel(@Id val id: Long, val label: String, @ManyToOne val depot: Depot)\n\n"
        "@Entity\nclass Depot(@Id val id: Long, val city: String)\n",
    CK + "ParcelRepository.kt":
        "package core\n\nimport org.springframework.data.repository.CrudRepository\n\n"
        "interface ParcelRepository : CrudRepository<Parcel, Long> {\n"
        "    fun findByLabel(label: String): List<Parcel>\n\n"
        "    fun findByDepotCity(city: String): List<Parcel>\n}\n",
    # ---- desktop: JavaFX
    "desktop/build.gradle":
        "plugins {\n    id 'java'\n    id 'org.openjfx.javafxplugin' version '0.1.0'\n}\n\n"
        "dependencies {\n    implementation 'org.openjfx:javafx-controls:21'\n}\n",
    DJ + "DesktopApp.java":
        "package desktop;\n\nimport javafx.application.Application;\nimport javafx.stage.Stage;\n\n"
        "public class DesktopApp extends Application {\n"
        "    @Override\n    public void start(Stage stage) {\n    }\n\n"
        "    @Override\n    public void stop() {\n    }\n}\n",
    DJ + "MainController.java":
        "package desktop;\n\nimport javafx.fxml.FXML;\n\n"
        "public class MainController {\n"
        "    @FXML\n    public void onSave() {\n    }\n\n"
        "    @FXML\n    public void onOpen() {\n    }\n\n"
        "    public void onOpen(String path) {\n    }\n}\n",
    FXML:
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<?import javafx.scene.control.Button?>\n<?import javafx.scene.layout.VBox?>\n"
        "<VBox xmlns:fx=\"http://javafx.com/fxml/1\" fx:controller=\"desktop.MainController\">\n"
        "  <Button fx:id=\"save\" onAction=\"#onSave\"/>\n"
        "  <Button fx:id=\"open\" onAction=\"#onOpen\"/>\n"
        "  <Button fx:id=\"gone\" onAction=\"#missing\"/>\n"
        "  <Button fx:id=\"bound\" onAction=\"$controller.handler\"/>\n"
        "</VBox>\n",
    FXML_UNKNOWN:
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<VBox xmlns:fx=\"http://javafx.com/fxml/1\" fx:controller=\"desktop.OtherController\">\n"
        "</VBox>\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw37")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw37-jvm-android")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    section = bundle["framework"]
    assert section["population"]["embedded"] is True and section["population"]["complete"] is True
    return section


def _a(name, member=None):
    return f"{A}{name}.kt#com.acme.app.{name}" + (f".{member}" if member else "")


SCREEN = A + "Screens.kt#com.acme.app.CartScreen"
CONTROLLER = DJ + "MainController.java#desktop.MainController"
PARCEL, DEPOT = CK + "Parcel.kt#core.Parcel", CK + "Parcel.kt#core.Depot"
REPO = CK + "ParcelRepository.kt#core.ParcelRepository"


def _regs(fw, kind, **where):
    out = [r for r in fw["population"]["registrations"] if r["kind"] == kind]
    for k, v in where.items():
        out = [r for r in out if (r["provenance"]["rule"] if k == "rule" else r.get(k)) == v]
    return out


def _decls(fw, kind):
    return {d["symbol"]: d for d in fw["population"]["declarations"] if d["kind"] == kind}


def _rels(fw, kind):
    return [r for r in fw["population"]["relations"] if r["kind"] == kind]


def _diags(fw, reason, framework):
    return [d for d in fw["population"]["diagnostics"] if d.get("reason") == reason and d["framework"] == framework]


def test_detection_is_per_module_scope(fw):
    by = {(d["framework"], d["scope"], d["language"]): d["status"] for d in fw["population"]["detections"]}
    for key in (("android", "app", "kotlin"), ("compose", "app", "kotlin"), ("hilt", "app", "kotlin"),
                ("dagger", "core", "java"), ("jakarta_persistence", "core", "kotlin"),
                ("spring_data", "core", "kotlin"), ("javafx", "desktop", "java")):
        assert by.get(key) == "EXACT", (key, by)
    assert not [k for k in by if k[0] == "android" and k[1] != "app"], by
    assert not [k for k in by if k[0] == "javafx" and k[1] != "desktop"], by


def test_android_lifecycle_contracts(fw):
    hooks = {r["target"]["symbol"]: r for r in _regs(fw, "LIFECYCLE_HOOK", framework="android")}
    phases = {k: (v["attributes"]["lifecycle"]["phase"], v["attributes"]["lifecycle"]["contract"]) for k, v in hooks.items()}
    assert phases == {
        _a("ShopApp", "onCreate"): ("create", "android.app.Application#onCreate"),
        _a("MainActivity", "onCreate"): ("create", "androidx.activity.ComponentActivity#onCreate"),
        _a("MainActivity", "onResume"): ("resume", "androidx.activity.ComponentActivity#onResume"),
        _a("SyncService", "onBind"): ("bind", "android.app.Service#onBind"),
        _a("BootReceiver", "onReceive"): ("receive", "android.content.BroadcastReceiver#onReceive"),
        _a("CartViewModel", "onCleared"): ("cleared", "androidx.lifecycle.ViewModel#onCleared"),
    }
    for r in hooks.values():
        assert (r["status"], r["mechanism"], r["language"]) == ("EXACT", "type_contract", "kotlin"), r
    main = hooks[_a("MainActivity", "onCreate")]
    assert main["site"]["caller_symbol"] == _a("MainActivity") and main["site"]["file"] == A + "MainActivity.kt"
    order = {r["dst"]: r["order"] for r in _rels(fw, "FRAMEWORK_LIFECYCLE") if r["src"] == _a("MainActivity")}
    assert order == {_a("MainActivity", "onCreate"): 1, _a("MainActivity", "onResume"): 3}


def test_manifest_components_are_runtime_entries(fw):
    entries = {r["target"]["symbol"]: r for r in _regs(fw, "RUNTIME_ENTRY", framework="android")}
    assert {k: v["attributes"]["entry"] for k, v in entries.items()} == {
        # `.ShopApp` resolves against the module's gradle namespace
        _a("ShopApp"): {"entry_kind": "application", "runtime": "android"},
        _a("MainActivity"): {"entry_kind": "activity", "runtime": "android", "launcher": True,
                             "intent_actions": ["android.intent.action.MAIN"]},
        _a("SyncService"): {"entry_kind": "service", "runtime": "android"},
        _a("BootReceiver"): {"entry_kind": "receiver", "runtime": "android",
                             "intent_actions": ["android.intent.action.BOOT_COMPLETED"]},
    }
    for r in entries.values():
        assert (r["status"], r["mechanism"], r["site"]["file"]) == ("EXACT", "config_file", MANIFEST), r
        assert r["target"]["target_kind"] == "type"
    assert entries[_a("MainActivity")]["provenance"]["rule"] == "android.manifest.activity"


def test_manifest_receiver_intent_filter_is_an_event_subscriber(fw):
    subs = _regs(fw, "EVENT_SUBSCRIBER", framework="android")
    assert len(subs) == 1
    r = subs[0]
    assert r["target"]["symbol"] == _a("BootReceiver", "onReceive") and r["status"] == "EXACT"
    ev = r["attributes"]["event"]
    assert (ev["bus"], ev["key_kind"], ev["key"], ev["key_status"]) == \
        ("android_broadcast", "string", "android.intent.action.BOOT_COMPLETED", "EXACT")
    assert ev["key_id"] == "event:android_broadcast:android.intent.action.BOOT_COMPLETED"


def test_manifest_class_that_does_not_exist_is_a_diagnostics_row(fw):
    rows = _diags(fw, "string_target_unmatched", "android")
    assert [(d["raw"], d["kind"], d["status"], d["component"]) for d in rows] == \
        [("com.acme.app.MissingActivity", "RUNTIME_ENTRY", "UNRESOLVED", "activity")]
    assert rows[0]["site"] == {"file": MANIFEST}


def test_hilt_application_and_absent_generated_classes(fw):
    entry = _regs(fw, "RUNTIME_ENTRY", framework="hilt")
    assert len(entry) == 1
    assert entry[0]["target"]["symbol"] == _a("ShopApp") and entry[0]["provenance"]["rule"] == "hilt.HiltAndroidApp"
    assert entry[0]["attributes"]["entry"] == {"entry_kind": "hilt_application", "runtime": "android", "di_root": True}
    # the generated Hilt_* base classes are not in the tree: rows, never edges
    rows = {d["raw"]: d for d in _diags(fw, "generated_absent", "hilt")}
    assert set(rows) == {"com.acme.app.ShopApp -> com.acme.app.Hilt_ShopApp",
                         "com.acme.app.MainActivity -> com.acme.app.Hilt_MainActivity"}
    assert rows["com.acme.app.ShopApp -> com.acme.app.Hilt_ShopApp"]["binding"] == "hilt_application_base"
    assert rows["com.acme.app.MainActivity -> com.acme.app.Hilt_MainActivity"]["binding"] == "hilt_entry_point_base"
    assert not [r for r in _rels(fw, "GENERATED_BINDING") if r["framework"] == "hilt"]


def test_composable_functions_are_components(fw):
    comps = _decls(fw, "COMPONENT")
    assert set(comps) == {SCREEN, A + "Screens.kt#com.acme.app.Badge"}
    c = comps[SCREEN]
    assert (c["framework"], c["status"], c["language"]) == ("compose", "EXACT", "kotlin")
    assert c["attributes"] == {"name": "CartScreen", "component_kind": "composable"}
    assert c["evidence"]["marker"] == "androidx.compose.runtime.Composable"


def test_compose_effect_lambdas_are_lifecycle_hooks(fw):
    hooks = {r["provenance"]["rule"]: r for r in _regs(fw, "LIFECYCLE_HOOK", framework="compose")}
    assert set(hooks) == {"compose.LaunchedEffect", "compose.DisposableEffect"}
    for rule, phase in (("compose.LaunchedEffect", "launched_effect"), ("compose.DisposableEffect", "disposable_effect")):
        r = hooks[rule]
        assert (r["status"], r["mechanism"], r["site"]["caller_symbol"]) == ("EXACT", "imperative_call", SCREEN), r
        assert r["target"]["symbol"].startswith(SCREEN + ".<lambda#")
        assert r["attributes"]["lifecycle"]["phase"] == phase and r["attributes"]["lifecycle"]["owner"] == SCREEN
        assert r["attributes"]["handler"] == {"anonymous": True}
    assert hooks["compose.LaunchedEffect"]["target"]["symbol"] != hooks["compose.DisposableEffect"]["target"]["symbol"]
    assert hooks["compose.LaunchedEffect"]["site"]["registrar"] == "androidx.compose.runtime.LaunchedEffect"


def test_local_look_alikes_prove_nothing(fw):
    # a local `Activity` base class, a local `LaunchedEffect` function: no record at all
    regs = json.dumps(fw["population"]["registrations"]) + json.dumps(fw["population"]["relations"])
    for needle in ("FakeScreen", "fake/Activity.kt", "NotUi", "fake/Local.kt"):
        assert needle not in regs, needle
    # a local `Composable` annotation: not a component, and said so
    assert not [s for s in _decls(fw, "COMPONENT") if "NotUi" in s]
    rows = _diags(fw, "registrar_unproven", "compose")
    assert [(d["raw"], d["site"]["file"], d["status"]) for d in rows] == \
        [("@Composable NotUi", A + "fake/Local.kt", "UNRESOLVED")]


def test_dagger_component_is_bound_to_its_generated_implementation(fw):
    component = CJ + "AppComponent.java#core.AppComponent"
    generated = CJ + "DaggerAppComponent.java"
    bindings = [r for r in _rels(fw, "GENERATED_BINDING") if r["framework"] == "dagger"]
    assert [(r["src"], r["dst"], r["status"]) for r in bindings] == \
        [(component, generated + "#core.DaggerAppComponent", "EXACT")]
    assert bindings[0]["attributes"]["binding"] == "component_implementation"
    assert bindings[0]["attributes"]["generator"] == "dagger.internal.codegen.ComponentProcessor"
    assert bindings[0]["attributes"]["generated_file"] == generated
    files = _decls(fw, "GENERATED_FILE")
    assert set(files) == {generated}
    assert files[generated]["status"] == "EXACT"
    assert files[generated]["attributes"] == {"generator": "dagger.internal.codegen.ComponentProcessor",
                                              "generator_family": "dagger", "marker": "jvm:@Generated",
                                              "linked": [component], "link_status": "EXACT"}


def test_dagger_component_without_generated_implementation_is_a_diagnostics_row(fw):
    rows = _diags(fw, "generated_absent", "dagger")
    assert [(d["raw"], d["kind"], d["status"], d["binding"]) for d in rows] == \
        [("core.TestComponent -> core.DaggerTestComponent", "GENERATED_BINDING", "UNRESOLVED", "component_implementation")]
    assert rows[0]["site"]["file"] == CJ + "TestComponent.java"


def test_kotlin_entities_from_primary_constructor_properties(fw):
    ents = _decls(fw, "ORM_ENTITY")
    assert set(ents) == {PARCEL, DEPOT}
    assert ents[PARCEL]["attributes"] == {"entity_kind": "model", "table": "parcels", "table_status": "EXACT",
                                          "table_source": "@Table(name)", "fields": ["depot", "id", "label"]}
    assert (ents[DEPOT]["attributes"]["table"], ents[DEPOT]["attributes"]["table_status"]) == ("Depot", "PARTIAL")
    assert ents[DEPOT]["attributes"]["fields"] == ["city", "id"]
    rels = _rels(fw, "ORM_RELATION")
    assert [(r["src"], r["dst"], r["language"]) for r in rels] == [(PARCEL, DEPOT, "kotlin")]
    assert rels[0]["attributes"] == {"field": "depot", "cardinality": "many_to_one", "owning_side": True}


def test_kotlin_spring_data_repository(fw):
    by_src = {r["src"]: r for r in _rels(fw, "GENERATED_BINDING") if r["framework"] == "spring_data"}
    assert set(by_src) == {REPO, REPO + ".findByLabel", REPO + ".findByDepotCity"}
    assert by_src[REPO]["dst"] == PARCEL and by_src[REPO]["attributes"]["id_type"] == "Long"
    assert by_src[REPO]["attributes"]["domain_is_entity"] is True
    nested = by_src[REPO + ".findByDepotCity"]["attributes"]["query"]
    assert nested["status"] == "EXACT" and nested["predicates"][0]["path"] == ["depot", "city"]
    assert by_src[REPO + ".findByLabel"]["attributes"]["query"]["predicates"][0]["path"] == ["label"]
    provider = _regs(fw, "DI_PROVIDER", framework="spring_data")
    assert [(r["target"]["symbol"], r["language"]) for r in provider] == [(REPO, "kotlin")]


def test_javafx_application_lifecycle(fw):
    hooks = {r["target"]["symbol"].rsplit(".", 1)[-1]: r for r in _regs(fw, "LIFECYCLE_HOOK", framework="javafx")}
    assert {k: v["attributes"]["lifecycle"]["phase"] for k, v in hooks.items()} == {"start": "start", "stop": "stop"}
    assert hooks["start"]["attributes"]["lifecycle"]["contract"] == "javafx.application.Application#start"
    assert hooks["start"]["site"]["caller_symbol"] == DJ + "DesktopApp.java#desktop.DesktopApp"


def test_fxml_handlers(fw):
    subs = {r["attributes"]["event"]["key"]: r for r in _regs(fw, "EVENT_SUBSCRIBER", framework="javafx")}
    assert set(subs) == {f"{FXML}:{name}.onAction" for name in ("save", "open", "gone", "bound")}
    for r in subs.values():
        ev = r["attributes"]["event"]
        assert (r["mechanism"], r["site"]["file"], r["site"]["caller_symbol"]) == ("config_file", FXML, CONTROLLER), r
        assert (ev["bus"], ev["key_kind"], ev["controller"], ev["event_attribute"]) == \
            ("javafx_fxml", "fxml_event", CONTROLLER, "onAction")
    save = subs[f"{FXML}:save.onAction"]
    assert (save["status"], save["target"]["symbol"]) == ("EXACT", CONTROLLER + ".onSave")
    # two `onOpen` overloads: the handler is not decided
    overloaded = subs[f"{FXML}:open.onAction"]
    assert overloaded["status"] == "AMBIGUOUS" and len(overloaded["target"]["candidates"]) == 2
    assert all(c.startswith(CONTROLLER + ".onOpen") for c in overloaded["target"]["candidates"])
    gone = subs[f"{FXML}:gone.onAction"]
    assert (gone["status"], gone["target"]["reason"], gone["target"]["raw"]) == \
        ("UNRESOLVED", "string_target_unmatched", "#missing")
    bound = subs[f"{FXML}:bound.onAction"]
    assert (bound["status"], bound["target"]["reason"]) == ("UNRESOLVED", "dynamic_expression")


def test_fxml_unknown_controller_is_a_diagnostics_row(fw):
    rows = _diags(fw, "string_target_unmatched", "javafx")
    assert [(d["raw"], d["kind"], d["site"]) for d in rows] == \
        [("desktop.OtherController", "EVENT_SUBSCRIBER", {"file": FXML_UNKNOWN})]
