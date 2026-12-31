# SPDX-License-Identifier: AGPL-3.0-only
"""Narrative templates for the refreshed demo pages (November 2026).

Every number comes from a {{placeholder}} resolved against the facts (build_demos.py refuses any template
containing a digit outside placeholders and `code spans`). Statements whose truth depends on the data are
guarded by assertions in extras.py. Finding kinds:
  finding     what the analysis shows
  verified    cross-checked against a second, separate reading of the source (named in the text); a spot check, not a proof
  changed     differs from the October 2026 demo of the same commit; the reason is stated
  limitation  what the analysis does not show or gets wrong here
"""

N = {}

def MORE_CALLS(why):
    """KS01 refresh: the module graph equals the October demo's; call resolution improved (asserted in extras.py)."""
    return ("Re-analyzed with the current analyzer, the same commit gives the same files, module dependencies and cycles "
            "as the October demo ({{R.nodes}} files, {{R.structural_pairs}} module dependencies, {{R.cycle_groups}} cycle "
            "groups). More calls resolve: {{call.resolved}} inside the repository, against {{oct.resolved}} in October, "
            "and more call sites are counted ({{call.sites}}, against {{oct.sites}}). "
            + why + " The analysis took {{run.seconds}} s with a peak of {{run.peak_mb}} MB (October: {{oct.seconds}} s, "
            "{{oct.peak_mb}} MB).")

N["flask"] = {
    "description": "Lightweight WSGI web framework for Python",
    "insight": "Flask's core package is one import cycle of {{R.largest}} modules, and a second reading of the package's imports, made as a cross-check, finds the same cycle. Most of that cycle never executes at import time.",
    "findings": [
        ["verified", "Cross-checked against a second reading of the source",
         "A second pass over the `import` statements in `src/flask`, using Python's `ast` module, finds {{x.truth_pairs}} internal import relations and the same {{x.truth_all}}-module cycle. On this sample the analyzer's import graph for the package agrees with it: no relation was missing or extra. This is one cross-check on one repository; it is not a proof that the analysis is complete."],
        ["finding", "Re-exports close the cycle",
         "The package's `__init__.py` re-exports names (`from .app import Flask as Flask`); the analyzer records {{x.reexport_edges}} such re-export imports. With them the cycle runs through `__init__.py`, `json/__init__.py` and `json/tag.py`."],
        ["limitation", "The cycle is not an import-time problem, and the analyzer does not say so",
         "Most of the cycle runs through imports inside `if TYPE_CHECKING:` blocks or inside functions. Without the type-checking imports the source's cycle has {{x.truth_runtime}} modules, and the imports Python executes at module load form no cycle at all. The analyzer reports its runtime cycle as {{x.runtime_reported}} modules, equal to the full one."],
        ["finding", "A second, intentional cycle in the examples",
         "`examples/javascript/js_example/__init__.py` imports `views` after creating the app, and `views.py` imports `app` back: the circular-import pattern Flask's documentation describes for packaging an application."],
        ["finding", "Framework registrations",
         "The analyzer identifies {{fw.inventory_totals.routes}} Flask route handlers with their HTTP method and path, {{fw.inventory_totals.providers}} pytest fixtures and {{fw.inventory_totals.scheduled}} Celery tasks, all with exact status."],
        ["finding", "Who calls what",
         "{{call.sites}} call sites were analyzed; {{call.resolved_pct}}% of them resolve to a function inside the repository. The most widely called symbol is `Flask` itself (called from {{x.top_called_files}} files), followed by `Scaffold.route`. `app.py` imports {{x.fan_out_app}} modules and is imported by {{x.fan_in_app}}."],
        ["changed", "Same graph, a few more calls resolved",
         MORE_CALLS("The additional calls go through parameters and attributes with a type annotation and through `super()`.")],
    ],
    "limitations": [
        "The analyzer does not separate `TYPE_CHECKING`-only imports in this repository, so the reported runtime cycle equals the full cycle.",
        "{{x.unresolved_pct}}% of call sites stay unresolved and {{x.ambiguous_pct}}% ambiguous, mostly calls on complex receivers and names shadowed by local variables.",
    ],
}

N["supermemory"] = {
    "description": "AI memory engine: TypeScript applications with Python SDK packages",
    "insight": "{{x.framework_count}} frameworks detected across a TypeScript and Python monorepo, from Next.js file routes to FastAPI handlers. Settings read from both languages are listed as shared configuration, not as dependencies; some Python relative imports are still missed.",
    "findings": [
        ["finding", "A utility hub and one small cycle",
         "`packages/lib/utils.ts` is the most imported file ({{R.top_importer_count}} importers), and there is one {{R.largest}}-file cycle in the memory-graph package."],
        ["changed", "Shared settings and package imports",
         "{{x.shared_variables}} environment variables are read by more than one file, {{x.cross_language_variables}} of them from both Python and TypeScript (`os.getenv` on one side, `process.env` on the other; for example `MODEL_NAME` in the SDK playground). They are listed as shared configuration and are not dependencies: files that read the same setting do not depend on each other. {{x.package_import_pairs}} module dependencies are new against October because imports of the repository's own packages by name (`@supermemory/tools/ai-sdk`) now resolve to the package's source file. Cycles are unchanged. Calls to imported TypeScript functions also resolve more often than in October: {{call.resolved}} resolved calls, against {{oct.resolved}}."],
        ["finding", "Framework inventory across both languages",
         "Detected: {{x.frameworks}}. The analyzer lists {{fw.inventory_totals.file_routes}} Next.js file routes, {{fw.inventory_totals.routes}} API route handlers, {{fw.inventory_totals.components}} React components and {{fw.inventory_totals.lifecycle}} lifecycle hooks. It also matches {{fw.cross_runtime.EXACT}} client-side requests to the server route they call; {{fw.cross_runtime.UNRESOLVED}} remain unresolved."],
        ["finding", "Call graph for TypeScript and Python",
         "{{call.sites}} call sites; {{call.resolved_pct}}% of them resolve inside the repository. The most widely called helper is `cn`, the class-name utility in `packages/lib/utils.ts` ({{x.top_called_files}} calling files)."],
        ["limitation", "Some Python imports are missed",
         "In the Python SDK packages, relative imports such as `from .connection import AgentSupermemory` are recorded as external ({{x.py_internal_as_external}} imports). These packages sit under folder names with hyphens, and the import is resolved to a module path spelled with underscores, which matches no file. We checked the source: the imports are internal."],
    ],
    "limitations": [
        "{{x.unresolved_pct}}% of call sites stay unresolved, mostly calls on objects whose type is not known statically.",
        "Duplicate-code and dead-code figures are candidates, not proof; {{x.dead_modules}} files are listed as possibly unused, including documentation snippets that are loaded by other tools.",
        "An environment-variable link says that both files read the same setting, not that one calls the other.",
    ],
}

N["prometheus"] = {
    "description": "Cloud-native monitoring system: Go backend with a TypeScript web UI",
    "insight": "Prometheus's Go packages have no import cycles; every remaining cycle is in the web UI. The Go call graph resolves {{x.go_resolved}} call sites inside the repository, and the analysis now runs in {{run.seconds}} s instead of {{oct.seconds}} s.",
    "findings": [
        ["finding", "Cycles are confined to the TypeScript UI",
         "{{R.cycle_groups}} cycle groups, all in `web/ui`. The largest ({{R.largest}} files) is in the older React app's graph pages. Go does not allow import cycles in production code, and test-only imports are left out of cycle detection."],
        ["finding", "Go call graph and interface relationships",
         "{{x.go_sites}} Go call sites were analyzed; {{x.go_resolved}} resolve to a function in the repository. The analyzer also records {{call.interface_satisfactions}} type-to-interface relationships. The most widely called function is `labels.FromStrings`, used from {{x.top_called_files}} files."],
        ["finding", "Frameworks and generated code",
         "Detected: {{x.frameworks}}. {{fw.inventory_totals.generated_files}} generated Go files are identified as protobuf output, so they can be told apart from hand-written code."],
        ["finding", "Foundational packages",
         "`discovery/targetgroup` is imported by {{R.top_importer_count}} packages. `model/labels` has no dependencies inside the repository and is imported by {{x.labels_importers}} packages."],
        ["changed", "Vendored code left out, a fraction of the time",
         "Re-analyzed with the current analyzer, the same commit gives the same {{R.nodes}} files and {{R.cycle_groups}} cycle groups as the October demo, but the largest cycle has {{R.largest}} files instead of {{oct.largest}}. The Flot plugins under `web/ui/react-app/src/vendor` are third-party code and are no longer analyzed ({{x.skipped_vendored}} files), so the plugin that imported the graph helpers is no longer part of the cycle. Module dependencies go from {{oct.pairs}} to {{R.structural_pairs}}: imports of the workspace package `codemirror-promql` by name now resolve to its entry file. More calls resolve, {{call.resolved}} inside the repository against {{oct.resolved}} in October; the additional ones are almost all in the TypeScript web UI. The analysis took {{run.seconds}} s with a peak of {{run.peak_mb}} MB (October: {{oct.seconds}} s, {{oct.peak_mb}} MB)."],
    ],
    "limitations": [
        "Per-node importer counts in the bundle include every relationship row (calls, type references, constructions). `discovery` shows {{x.discovery_rows}} rows from {{x.discovery_distinct}} packages; this page uses distinct counts.",
        "Go nodes are packages, so file-level questions need the call graph or the source.",
        "Vendored third-party code is not analyzed. The Flot plugins appear in the graph only as targets of the `require` calls that load them.",
        "{{x.unresolved_pct}}% of call sites stay unresolved, mostly method calls on values whose type is not resolved statically; {{x.external_pct}}% call into the standard library or third-party modules.",
    ],
}

N["fastify"] = {
    "description": "Fast, low-overhead web framework for Node.js",
    "insight": "Fastify is cycle-free with one central hub, `fastify.js`. For this CommonJS code base the call graph adds little: most calls go through module objects that are not resolved statically.",
    "findings": [
        ["finding", "No dependency cycles",
         "No cycle in the module graph. `fastify.js` is imported by {{R.top_importer_count}} files; `lib/symbols.js` is the next most shared module."],
        ["finding", "A test-heavy repository",
         "{{R.test_files}} of the {{R.nodes}} analyzed files are tests, which is why the largest zones are test folders."],
        ["limitation", "Call resolution is weak for CommonJS",
         "Of {{call.sites}} call sites only {{call.resolved_pct}}% of them resolve inside the repository, and {{x.cross_file_resolved}} of the resolved calls cross files. Functions taken from `require` by name (`const { hookRunnerApplication } = require('./lib/hooks')`) now resolve, but most calls go through module objects and plugin instances, which the analyzer does not resolve."],
        ["limitation", "No framework structure detected",
         "Fastify is itself the framework, and its plugin registrations are not recognized as routes or handlers. The analyzer records only the package entry point."],
        ["changed", "Many more call sites counted",
         "Re-analyzed with the current analyzer, the same commit still has no cycle. It gives {{R.nodes}} files and {{R.structural_pairs}} module dependencies, against {{oct.files}} and {{oct.pairs}} in October: a `.mts` module of the type tests is now analyzed. The analyzer now also counts calls made outside any named function, such as those in the anonymous callbacks of a test file ({{x.file_level_pct}}% of the call sites). Call sites grow from {{oct.sites}} to {{call.sites}}, most of them in tests, and {{call.resolved}} resolve inside the repository, against {{oct.resolved}} in October. The analysis took {{run.seconds}} s with a peak of {{run.peak_mb}} MB (October: {{oct.seconds}} s, {{oct.peak_mb}} MB)."],
    ],
    "limitations": [
        "The call graph covers little of this repository; use the module graph and the hub summary.",
    ],
}

N["gson"] = {
    "description": "Google's JSON serialization library for Java",
    "insight": "Java classes in the same package use each other without import statements. The analyzer records {{x.same_package_no_import}} such dependencies, which reveals a {{R.largest}}-class cycle running between Gson's public API and its internal adapters.",
    "findings": [
        ["finding", "Same-package dependencies",
         "A class can use another class from its own package with no import statement. The analyzer records {{x.same_package}} dependencies between classes of the same package, {{x.same_package_no_import}} of them without any import, found through type references, constructor calls and inheritance. For example, `Gson.java` uses `FormattingStyle` and `JsonElement.java` uses `JsonArray` with no import; we checked both in the source."],
        ["finding", "Cycles between the API and the internals",
         "The main cycle has {{R.largest}} classes and the JSON tree-model cycle {{R.second}}. The main cycle crosses packages: `Gson.java` imports the internal adapter classes, and `internal/bind/TypeAdapters.java` imports `Gson` back."],
        ["finding", "Test classes are analyzed",
         "{{R.test_files}} of the {{R.nodes}} analyzed files are test classes, so tests appear in the graph and can be mapped to the code they exercise. `Gson.java` is the most imported class ({{R.top_importer_count}} importers), {{x.top_from_tests}} of them test classes; counting production importers only, `JsonReader.java` comes first ({{x.production_top_count}})."],
        ["finding", "Method calls",
         "{{call.sites}} call sites; {{call.resolved_pct}}% of them resolve to a method or constructor in the repository: constructor calls first, then calls on a declared type whose subclasses override the method, then overloaded methods chosen by argument types. A call on a type whose method is overridden in subclasses resolves to the method of the declared type and is marked as dynamically dispatched ({{x.virtual_dispatch}} calls, for example `getAsString` on a `JsonElement`). When several overloads fit the arguments, the call is shown as ambiguous ({{x.ambiguous_overloads}} calls)."],
        ["changed", "Test classes added, cycles unchanged",
         "Re-analyzed with the current analyzer, the same commit now includes its Java test classes: {{R.nodes}} files and {{R.structural_pairs}} module dependencies, against {{oct.files}} and {{oct.pairs}} in October. The cycles do not change ({{R.cycle_groups}} groups, the largest with {{R.largest}} classes). Call sites grow from {{oct.sites}} to {{call.sites}}; {{call.resolved}} resolve inside the repository, against {{oct.resolved}} in October. Calls on variables, fields and parameters with a declared type now resolve to that type's method, constructor calls are part of the call graph, and overloads are chosen by argument types. The analysis took {{run.seconds}} s with a peak of {{run.peak_mb}} MB (October: {{oct.seconds}} s, {{oct.peak_mb}} MB)."],
    ],
    "limitations": [
        "Java edges do not record whether the importing file is a test, so importer counts and the hub ranking include test classes.",
        "The bundle reports no Java function count in its summary (methods are recorded per class), so this page does not show one.",
        "{{x.unresolved_pct}}% of call sites stay unresolved, mostly calls on local variables and chained expressions whose type is not tracked.",
    ],
}

N["tokio"] = {
    "description": "Asynchronous runtime for Rust",
    "insight": "Tokio's largest reported cycle ({{R.largest}} modules) spans {{x.crates_in_largest}} crates, but the way back between crates goes only through test code. In Rust, module cycles inside a crate are normal structure, not a defect.",
    "findings": [
        ["verified", "The largest cycle closes only through test code",
         "The largest group links `tokio`, `tokio-stream`, `tokio-util` and `tokio-test`. Cargo does not allow cycles between normal crate dependencies; `tokio-test` depends on `tokio`, and the way back exists only because modules of `tokio` and `tokio-util` use `tokio_test` in test code (`tokio/src/task/coop/mod.rs` contains a `#[cfg(test)]` module with `use tokio_test::*`, and the test modules under `tokio/src/sync/tests` do the same). The analysis checks that every module that reaches `tokio-test` is a test module; we checked the first in the source. The analyzer does not mark Rust test code as test-only, so such cycles are reported as if they were production structure."],
        ["finding", "A module declaration alone is not a dependency",
         "{{x.mod_decl_edges}} links are `mod child;` declarations: a parent module saying where its child lives. A declaration alone does not make the parent depend on the child, so the {{x.mod_decl_only}} links that are nothing more are kept for navigation but left out of the cycle count; the other {{x.mod_decl_used}} are also real uses (`mod child;` followed by `pub use child::Item;`) and stay. Counting the declaration-only links as well, the largest group would have {{x.largest_with_decls}} modules instead of {{R.largest}}. The declaration links carry the reason `rust_mod_declaration` in the bundle."],
        ["finding", "Cycles within a crate are allowed in Rust",
         "Modules of one crate may refer to each other freely, so the other groups describe how tightly parts of a crate are bound rather than a defect. For example, the second-largest group ({{R.second}} files) is the codec modules of `tokio-util` (`framed`, `framed_read`, `framed_write` and the codecs that use them). Such cycles limit how code could be split into separate crates; they do not cause load-order problems."],
        ["finding", "The most shared module",
         "`tokio/src/io/mod.rs` is imported by {{R.top_importer_count}} modules."],
        ["finding", "Call graph",
         "{{call.sites}} call sites; {{call.resolved_pct}}% of them resolve inside the repository. `spawn`, the function that starts a task on the runtime, is called from {{x.top_called_files}} files."],
        ["changed", "More module dependencies, more calls resolved",
         "Re-analyzed with the current analyzer, the same commit gives the same {{R.nodes}} files as the October demo, but {{R.structural_pairs}} module dependencies against {{oct.pairs}}, {{R.cycle_groups}} cycle groups against {{oct.cycle_groups}}, and a largest cycle of {{R.largest}} modules against {{oct.largest}}. Tokio wraps whole groups of items in macros such as `cfg_io!` that only attach a `#[cfg]`; the analyzer now reads the `mod` declarations and `use` items inside them, and reads imports written relative to the module (`use child::Item;`), so modules and links that were left out of the graph are in it and the groups merge. More calls resolve: {{call.resolved}} inside the repository, against {{oct.resolved}}, and more call sites are counted ({{call.sites}}, against {{oct.sites}}). Method calls on typed parameters and struct fields, builder chains whose methods return `Self`, and associated functions called through a re-exported type now resolve. The analysis took {{run.seconds}} s with a peak of {{run.peak_mb}} MB (October: {{oct.seconds}} s, {{oct.peak_mb}} MB)."],
    ],
    "limitations": [
        "Integration tests under `tokio/tests` are not classified as tests ({{R.test_files}} test files reported), so test-related views undercount.",
        "{{x.unresolved_pct}}% of call sites stay unresolved, mostly method calls on receivers whose type is inferred by the compiler.",
    ],
}

N["arrow"] = {
    "description": "Functional programming toolkit for Kotlin Multiplatform",
    "insight": "Arrow's largest production cycle has {{R.largest}} files, at the heart of its error-handling types. Most entry points are generated documentation examples.",
    "findings": [
        ["finding", "The largest production cycle",
         "`Either.kt`, `NonEmptyList.kt`, `NonEmptySet.kt`, `Raise.kt` and `RaiseAccumulate.kt` depend on each other. These are Arrow's core error-handling types."],
        ["finding", "Generated documentation examples and entry points",
         "{{x.knit_files}} of the analyzed files are documentation examples generated by the Knit tool under `jvmTest/kotlin/examples`. The analyzer lists {{fw.inventory_totals.entries}} program entry points ({{x.example_entries}} of them those examples' `main` functions) and {{fw.inventory_totals.routes}} Ktor routes in the `arrow-raise-ktor-server` integration."],
        ["finding", "Call graph",
         "{{call.sites}} call sites; {{call.resolved_pct}}% of them resolve inside the repository. `atomically` in the STM module is called from {{x.top_called_files}} files."],
        ["limitation", "Multiplatform declarations resolve to one source set",
         "An import of `arrow.atomic.Atomic` can mean several platform-specific `actual` declarations. The analyzer links it to one of them (`{{x.atomic_source_set}}`), so dependencies on platform-specific code reflect that choice."],
        ["changed", "Same graph, many more calls resolved",
         MORE_CALLS("Kotlin calls are now resolved with the type information of the Kotlin compiler itself (without building the project): calls on inferred types, call chains, scope functions such as `let` and `apply`, and extension functions such as `left()` and `right()`. Constructor calls are now part of the call graph.")],
    ],
    "limitations": [
        "Most of `Either.kt`'s importers are tests: {{R.top_importer_count}} production files import it.",
        "{{x.unresolved_pct}}% of call sites stay unresolved, mostly calls on receivers whose type the analysis could not determine.",
    ],
}

N["lobsters"] = {
    "description": "Rails link-aggregation site (the code behind lobste.rs)",
    "insight": "{{fw.inventory_totals.routes}} Rails routes mapped to controller actions, and a {{x.assoc_cycle}}-model cycle formed by ActiveRecord associations. The largest cycle is now reported without the reopened-`Rails` artifact that inflated it in October.",
    "findings": [
        ["verified", "Routes and controller hooks",
         "The analyzer reads `config/routes.rb` and maps {{fw.inventory_totals.routes}} routes to their controller actions (for example `/404` to `AboutController#four_oh_four`; checked in the source). It also records {{fw.inventory_totals.lifecycle}} lifecycle hooks such as `before_action` filters, all with exact status."],
        ["finding", "The model cycle",
         "The associations between models (`has_many`, `belongs_to` and similar) alone form a cycle of {{x.assoc_cycle}} models. In Rails this is expected: associations are declared on both sides."],
        ["changed", "A reopened-constant artifact is gone",
         "The October demo reported a cycle of {{oct.largest}} files. `config/initializers/console_methods.rb` reopens `module Rails` only to nest console helpers, yet every `Rails.application` or `Rails.cache` call in the application was attributed to that file, and the file's own call to `User` closed a loop; `lib/tasks/build.rake` likewise attracted the specs' `RSpec.describe` calls. The current analyzer attributes a call on a constant to a repository file only when the repository defines methods for that constant, so these {{x.pairs_lost_reopen}} spurious module dependencies are gone. The largest cycle now has {{R.largest}} files: the same files the October page found once the artifact was set aside, which we checked in the source then."],
        ["changed", "Smaller corrections",
         "A controller's `params.require(:story)` was read in October as a `require` of `story.rb`; the {{x.pairs_lost_requires}} module dependencies this produced are gone. Third-party JavaScript under `vendor/` is no longer analyzed ({{x.skipped_vendored_js}} files), so the page shows {{R.nodes}} files, against {{oct.files}} in October."],
        ["finding", "Inheritance and calls",
         "The analyzer records {{x.inherit_links}} inheritance links (for example, the moderation controllers inheriting from `Mod::ModController`). {{call.sites}} call sites were analyzed and {{call.resolved_pct}}% of them resolve inside the repository."],
        ["changed", "Uses of other files' constants are no longer counted as calls",
         "In October, a method call on the value of another file's constant, such as `User::NEW_USER_DAYS + 1` in a spec, was counted as a call into that file. It no longer is, because the method belongs to the value (here an integer), not to the file. The files still use those constants, so the {{x.pairs_lost_constants}} module dependencies that came only from such uses are now missing from the graph."],
    ],
    "limitations": [
        "Uses of value constants defined in other files (`User::NEW_USER_DAYS`) do not create a dependency on those files; the {{x.pairs_lost_constants}} such dependencies we found are missing from the module graph.",
        "{{x.external_pct}}% of call sites are to methods the repository does not declare (Rails and gems). A call on a receiver of unknown type whose method name the repository does declare stays unresolved instead of being counted as external.",
    ],
}

N["eshop"] = {
    "description": "Microsoft's reference .NET microservices application (ASP.NET Core, gRPC, .NET MAUI)",
    "selection": "default-branch HEAD on 2026-10-15 (the commit used for the language-expansion benchmarks)",
    "insight": "The new C# analyzer reads eShop's {{x.projects}} projects with the Roslyn compiler's semantic model, without building or restoring anything: a separate count of the declared types found the same ones, and {{x.cs_in_repo_pct}}% of the C# calls that could reach the repository resolve to a declaration in it.",
    "findings": [
        ["verified", "Declarations cross-checked with a separate scan",
         "A separate scan of the source for `class`, `interface`, `record`, `struct` and `enum` declarations (comments and string contents removed) finds the same types as the analyzer in every one of the {{x.types_files}} C# files: {{x.types_src}} declarations."],
        ["finding", "Semantic call resolution without a build",
         "{{x.cs_sites}} C# call sites; {{x.cs_resolved}} resolve to a method or constructor declared in the repository, through overloads, extension methods, generics and project references. Nothing in the repository is built or executed: project files are read as data, and the .NET reference assemblies come with the analyzer."],
        ["limitation", "NuGet packages are not restored",
         "Calls into NuGet packages (Entity Framework, MediatR, Aspire and others) cannot be bound by the compiler, because the analyzer never restores packages. {{x.cs_external_undeclared}} calls whose method name no class of the repository declares are counted as calls to library code. {{x.missing_dep}} more ({{x.missing_dep_pct}}% of the unresolved ones) are marked as missing dependencies rather than guessed, because a method of that name exists in the repository."],
        ["finding", "Endpoints and services",
         "The ASP.NET Core adapter records {{x.routes}} route handlers ({{x.routes_exact_path}} with an exact path), {{x.di}} dependency-injection registrations and {{x.entries}} program entry points."],
        ["limitation", "Versioned minimal APIs stay unproven",
         "The catalog, ordering and webhooks APIs register their endpoints on route groups created by the `Asp.Versioning` package (`NewVersionedApi`, `HasApiVersion`). Without that package the calls cannot be bound to ASP.NET Core, so their {{x.src_map_calls}} literal `Map…` registrations are reported as unproven rather than as routes: the analyzer lists a registration only when the compiler proves it."],
    ],
    "limitations": [
        "Identity.API's MVC controllers use conventional routing; their action paths come from route patterns configured at startup and are reported as unresolved.",
        "Razor and Blazor markup (`.razor`, `.cshtml`) and XAML are not analyzed; code-behind `.cs` files are.",
        "{{x.unresolved_pct}}% of call sites stay unresolved; the largest share ({{x.missing_dep_pct}}% of them) are calls into packages that are not restored, followed by calls on expressions whose type could not be determined and by calls on `this` of a method the class does not declare, inherited from a base type in a package that is not restored (such as MAUI's `GetValue` and `SetValue`).",
    ],
}

N["bookstack"] = {
    "description": "Self-hosted documentation and wiki platform built with Laravel",
    "selection": "default-branch HEAD on 2026-10-18 (the commit used for the language-expansion benchmarks)",
    "insight": "The new PHP analyzer finds all {{x.src_routes}} literal Laravel route registrations in BookStack, {{x.routes_exact_target}} of them with an exact controller action, and {{x.psr4_ok}} of the {{x.psr4_checked}} classes it declares sit exactly where Composer's `PSR-4` autoloading expects them. Laravel's dynamic APIs leave {{x.php_unres_pct}}% of the PHP call sites unresolved, and the page says which.",
    "findings": [
        ["verified", "Routes checked against the source",
         "A separate count of literal `Route::get|post|put|patch|delete(...)` registrations in `routes/web.php` and `routes/api.php` finds {{x.src_routes}}; the analyzer's route inventory has the same number for those files, and {{x.routes_exact_target}} of its {{x.routes}} routes point to an exact controller method."],
        ["verified", "Classes checked against the autoloading rules",
         "For {{x.psr4_checked}} classes, interfaces, traits and enums the analyzer declares under the `composer.json` `PSR-4` directories, {{x.psr4_ok}} are in exactly the file `PSR-4` prescribes; the exception is a helper class defined inside a test file. Composer itself is never run."],
        ["finding", "Calls inside the repository",
         "{{x.php_sites}} PHP call sites; {{x.php_resolved}} ({{x.php_resolved_pct}}%) resolve to a method or function declared in BookStack, through `$this`, static calls, typed parameters and typed or promoted properties."],
        ["limitation", "Laravel's dynamic APIs are not resolved",
         "{{x.unres_expr}} calls are on chained expressions whose type is unknown without the framework source (query builders, `->first()->...`), {{x.unres_inherited}} are methods inherited from framework base classes such as Eloquent's `Model`, and {{x.unres_helpers}} are Laravel helper functions (`config()`, `trans()`, `redirect()`). The framework is never installed, so these stay unresolved instead of being guessed."],
        ["finding", "Commands and templates",
         "{{x.commands}} Artisan commands are recorded as entry points. The {{x.blade}} Blade templates are parsed as PHP files; their directives are template text, not PHP code, so they contribute files but almost no calls."],
    ],
    "limitations": [
        "Route middleware and names added after the registration call (`->middleware()`, `->name()`) are not recorded; group-level prefixes are.",
        "Minified third-party files are not analyzed: {{x.skipped_minified}} files, among them the bundled TinyMCE editor under `public/libs`.",
        "{{x.unresolved_pct}}% of call sites stay unresolved: {{x.unres_php_share}}% of them are PHP calls on Laravel facades, Eloquent query builders and helper functions, and {{x.unres_js_share}}% are calls in the project's front-end JavaScript on values whose type is not known statically.",
    ],
}

# ------------------------------------------------------------------ syntax-mode languages (2026-12-03)
SYNTAX_SELECTION = "default-branch HEAD when the syntax-mode demos were added (December 2026)"
# 2026-12-03: C / C++ calls are bound by clang's front end, without a build (clang_refine.py). The numbers are the
# analysis's own report (extras._clang_facts).
CLANG_BOUND = ("clang's front end parsed {{x.clang_units_parsed}} of the {{x.clang_units}} source files as "
               "translation units, with include directories inferred from the repository's own `#include` lines "
               "({{x.clang_include_dirs}} directories) and the headers of a standard toolchain. Nothing was built, "
               "configured or run. A call clang binds to a function the repository "
               "defines is reported with that function: {{x.semantic_calls}} of the {{x.lang_resolved}} resolved "
               "call sites ({{x.semantic_pct}}%). The other {{x.syntax_calls}} are in code clang gave no answer for "
               "and are resolved from the syntax, by declared names.")

# 2026-12-03 (review): the sample is labelled by an AI model, and the page says so. `x.sample_by` / `x.sample_caveat`
# come from the evidence file's `labeller` (extras._syntax_facts), so a human-labelled or human-audited sample
# changes the wording by itself.
SAMPLE_TITLE = "A random sample of resolved calls, reviewed"
SAMPLE_TEXT = ("{{x.sample_n}} resolved call sites were drawn at random from the {{x.sample_population}} this analysis "
               "resolved; {{x.sample_in_tests}} of the {{x.sample_n}} are in test code. {{x.sample_by_cap}} was given the source and, "
               "for each site, the function or method the analyzer names, without the analyzer's reasoning, and judged "
               "{{x.sample_correct}} correct, {{x.sample_incorrect}} incorrect and {{x.sample_unclear}} undecidable. "
               "{{x.sample_caveat}}A call counts as correct when it reaches the method of that name on the named type; "
               "overloads of a name are not told apart. Callees judged incorrect: {{x.sample_wrong_callees}}. The "
               "sample and every label are in the download, under `verification/`.")
SCAN_NOTE = ("The scan starts from the files the analyzer lists and compares names per file, without namespaces, so it "
             "shows what is missed inside those files, not files the analysis left out. {{x.disk_note}} Every difference "
             "is in the download, under `verification/`.")
HEADLINE_NOTE = "{{x.headline_note}}"

N["jq"] = {
    "description": "Command-line JSON processor written in C",
    "selection": SYNTAX_SELECTION,
    "insight": "jq is analyzed without building it: clang's front end parses each C file and binds its calls by the compiler's own name lookup. {{x.lang_in_repo_pct}}% of the C calls that can reach jq's own code resolve to a function in it. In a random sample of {{x.sample_n}} resolved calls, {{x.sample_by}} judged {{x.sample_correct}} correct{{x.sample_insight_caveat}}.",
    "findings": [
        ["verified", "Includes, types and functions compared with a separate scan of the source",
         "A separate scan of the source with regular expressions (comments and strings blanked; quoted `#include` paths resolved as a build with `src` and `vendor` on the include path would) finds the same includes as the analyzer in {{x.inc_identical}} of the {{x.files}} C and C++ files, the same struct, union and enum definitions in {{x.types_identical}}, and the same function definitions in {{x.fn_identical}}. In all, the scan finds {{x.fn_only_src}} function definitions and {{x.types_only_src}} type definitions the analyzer does not have; they are in the files it reads only in part. " + SCAN_NOTE],
        ["finding", SAMPLE_TITLE, SAMPLE_TEXT],
        ["finding", "Calls bound by clang, without a build", CLANG_BOUND],
        ["finding", "Calls outside the repository are named",
         "{{x.lang_external}} call sites reach something jq does not define, mostly the C library and POSIX; they are reported as calls outside the repository. Where clang parsed the file, that is the declaration it found in a system header. A call clang could bind only to a declaration it made up itself, because a header was missing, is not counted as outside the repository."],
        ["finding", "jq's own macros are followed",
         "{{x.clang_macro_rows}} uses of function-like macros that jq defines itself (`BLOCK`, `JVP_HAS_KIND`) are replaced by the calls their expansion makes. {{x.macro_calls}} such uses are in code clang gave no answer for; they cannot be followed and are counted as macro invocations, not as resolved or unresolved calls (see the call-resolution section)."],
        ["limitation", "No build configuration",
         "The analysis does not run jq's `configure` or its build, so the `HAVE_...` switches are not set and the files the build generates (`src/builtin.inc`, `src/version.h`) are absent, as is the Oniguruma library's header. clang reports {{x.clang_errors}} errors in {{x.clang_units_with_errors}} files and skips the code those switches leave out; the {{x.clang_unanswered}} call sites it gave no answer for include that code and uses of the C library's own macros. They keep their syntax results, where both branches of an `#ifdef` are read. Where the branches of an `#ifdef` give a function different names (`umain` on Windows, `main` elsewhere, in `src/main.c`), the analysis has the first."],
        ["limitation", "Some files are read in part",
         "The declarations (files, types, functions) still come from the syntax. {{x.parse_recovered}} of the {{x.files}} files contain code the C grammar cannot read without expanding macros first. The analyzer keeps every declaration and call it can parse in them and marks those files as recovered rather than complete; the functions it loses there are the ones the scan above finds."],
    ],
    "limitations": [
        "Vendored third-party code is not analyzed ({{x.skipped_vendored}} files), among them the bundled decNumber library under `vendor/`.",
        "A call through a function pointer has no named target and stays unresolved.",
        "{{x.lang_unresolved_pct}}% of the C call sites stay unresolved.",
        HEADLINE_NOTE,
    ],
}

N["leveldb"] = {
    "description": "Google's key-value storage library, in C++",
    "selection": SYNTAX_SELECTION,
    "insight": "LevelDB is analyzed without building it: clang's front end parses each C++ file and binds its calls by the language's own rules for overloads, namespaces and member lookup. {{x.lang_in_repo_pct}}% of the C++ calls that can reach its own code resolve. In a random sample of {{x.sample_n}} resolved calls, {{x.sample_by}} judged {{x.sample_correct}} correct{{x.sample_insight_caveat}}.",
    "findings": [
        ["verified", "Includes and types compared with a separate scan of the source",
         "A separate scan of the source with regular expressions finds the same quoted includes as the analyzer in {{x.inc_identical}} of the {{x.files}} C and C++ files (resolved as the build does, with the repository root and `include/` on the include path) and the same class, struct, union and enum definitions in {{x.types_identical}}. In all, the scan finds {{x.types_only_src}} type definitions the analyzer does not have; most are types defined inside a function body, which the analyzer does not record. " + SCAN_NOTE],
        ["finding", SAMPLE_TITLE, SAMPLE_TEXT],
        ["finding", "Calls bound by clang, without a build", CLANG_BOUND],
        ["finding", "Calls through LevelDB's interfaces",
         "{{x.iface_calls}} call sites are calls on the abstract interfaces LevelDB is built on (`Iterator`, `Env`, `Comparator`). Such a call is bound to the interface's method, the declaration the compiler binds it to; which implementation runs is decided at run time and is not claimed."],
        ["finding", "Constructors, conversions and operators",
         "{{x.clang_calls_added}} resolved call sites are calls the syntax analysis has no record of: a constructor run by a declaration (`Slice key(data)`), an implicit conversion to a LevelDB type, an overloaded operator, a call in code the grammar could not read. They come from clang's tree and are bound to the function LevelDB defines."],
        ["finding", "Tests are parsed without GoogleTest",
         "LevelDB's checkout does not carry GoogleTest (it is a git submodule). The test files are parsed against stand-in declarations of GoogleTest's macros, which give `TEST` and `TEST_F` their shape and nothing of its behaviour, so the calls in test bodies are bound too: test calls to fixture helpers such as `Put`, `Get` and `Reopen` resolve. LevelDB's benchmark programs each define their own `Benchmark` class; the analyzer keeps them apart by file."],
        ["limitation", "Files clang could not parse cleanly",
         "clang reports {{x.clang_errors}} errors in {{x.clang_units_with_errors}} of the {{x.clang_units}} files. Most are in tests that also use GoogleMock, for which there is no stand-in; most of the others are in `util/env_windows.cc`, which needs Windows headers, and in the benchmark programs, which need SQLite, Kyoto Cabinet and Google Benchmark. Parsing goes on after an error; the {{x.clang_unanswered}} call sites clang gave no answer for keep their syntax results."],
    ],
    "limitations": [
        "The declarations (files, types, functions) come from the syntax: {{x.parse_recovered}} of the {{x.files}} files contain code the C++ grammar cannot read without the preprocessor and are marked as recovered.",
        "A call on an interface is not followed to the implementations that may run.",
        "A call through a `std::function`, a function pointer or a lambda has no named target and stays unresolved.",
        "{{x.lang_unresolved_pct}}% of the C++ call sites stay unresolved.",
        HEADLINE_NOTE,
    ],
}

N["alamofire"] = {
    "description": "HTTP networking library for Swift",
    "selection": SYNTAX_SELECTION,
    "insight": "Alamofire is read from its Swift syntax without the compiler. {{x.lang_in_repo_pct}}% of the Swift calls that can reach its own code resolve, through declared and initialized types, superclasses, protocol extensions and the return types of chained calls such as `AF.request(url).validate()`. In a random sample of {{x.sample_n}} resolved calls, {{x.sample_by}} judged {{x.sample_correct}} correct{{x.sample_insight_caveat}}.",
    "findings": [
        ["verified", "Types compared with a separate scan of the source",
         "A separate scan of the source with regular expressions finds the same class, struct, enum, actor and protocol declarations as the analyzer in {{x.types_identical}} of the {{x.files}} Swift files. The analyzer lacks {{x.types_only_src}} of the {{x.types_src}} declarations the scan finds; those checked by hand are types declared inside a function body (helpers of single tests), which it does not record. " + SCAN_NOTE],
        ["finding", SAMPLE_TITLE, SAMPLE_TEXT],
        ["finding", "Chains typed by declarations",
         "{{x.typed_calls}} call sites resolve through a receiver's type taken from declarations: parameters, stored and static properties, `let` initializers, globals such as `AF`, and the declared return type of the previous call in a chain (`-> Self` keeps the chain's type). A call's argument labels must fit an overload the type declares, so `.receive(on:)` is not mistaken for a type's own `receive(subscriber:)`."],
        ["limitation", "Closures and inferred types",
         "{{x.unknown_var}} call sites are on values whose type is not written (closure parameters such as `request in`, values only the compiler's type inference can type), and {{x.unknown_expr}} on expressions of that kind (`$0.validate()`, the result of an untyped call); they stay unresolved."],
        ["limitation", "Implicit initializers",
         "{{x.not_found_new}} constructions call an initializer that is not written in the source, such as a struct's memberwise initializer; there is no declaration to point them to, so they stay unresolved."],
    ],
    "limitations": [
        "Overloads that differ only in their parameter types are not told apart without the compiler: a call can be bound to the library's method when an extension elsewhere (Alamofire's tests add some) declares an overload of the same name and labels that the argument's type selects.",
        "Files with `#if` blocks between a type's members are read with every branch, so declarations that exist on only one platform are all present.",
        "{{x.parse_recovered}} of the {{x.files}} files are read in part; the analyzer keeps what it can parse and marks them as recovered.",
        "{{x.lang_unresolved_pct}}% of the Swift call sites stay unresolved.",
        HEADLINE_NOTE,
    ],
}

N["gitbucket"] = {
    "description": "Self-hosted Git platform written in Scala",
    "selection": SYNTAX_SELECTION,
    "insight": "GitBucket is a Scala web application read from its syntax without the compiler. Its controllers are assembled from service traits, and calls bind through mixins, self-types and wildcard-imported objects: {{x.lang_in_repo_pct}}% of the Scala calls that can reach its own code resolve. In a random sample of {{x.sample_n}} resolved calls, {{x.sample_by}} judged {{x.sample_correct}} correct{{x.sample_insight_caveat}}.",
    "findings": [
        ["verified", "Types compared with a separate scan of the source",
         "A separate scan of the source with regular expressions finds the same class, object, trait and enum declarations as the analyzer in {{x.types_identical}} of the {{x.files}} Scala files (a companion object and its class count as the same name); it finds {{x.types_only_src}} declarations the analyzer does not have, and the analyzer {{x.types_only_an}} the scan does not. " + SCAN_NOTE],
        ["finding", SAMPLE_TITLE, SAMPLE_TEXT],
        ["finding", "Traits, self-types and imported objects",
         "{{x.inherited_calls}} call sites resolve to a method the calling type inherits rather than declares: from a superclass, a mixed-in trait or a self-type trait (`self: RepositoryService with AccountService =>`). Unqualified calls also bind through objects imported with a wildcard (`import gitbucket.core.util.StringUtil._`)."],
        ["finding", "Mostly library code",
         "{{x.lang_external_pct}}% of the Scala call sites go to libraries (Slick queries, Scalatra, JGit, the Scala library) and are reported as calls outside the repository."],
        ["limitation", "Lambdas, implicits and inferred types",
         "{{x.unknown_var}} call sites are on values whose type is not written (lambda parameters such as `repo =>`, values returned by library calls), and {{x.unknown_expr}} on expressions, {{x.placeholder_expr}} of them on the placeholder `_` (`_.userName`), the rest on chains whose type depends on implicit conversions or inferred result types; without the compiler they stay unresolved."],
    ],
    "limitations": [
        "Overloads are told apart by name only. Constructing a case class goes through the `apply` the compiler generates; when the companion object also writes an `apply`, the analyzer names the written one.",
        "The {{x.java_files}} Java files are analyzed by the Java analyzer in the same run.",
        "Calls written without parentheses (`repository.owner`) are member accesses to the grammar and are not counted as call sites.",
        "{{x.lang_unresolved_pct}}% of the Scala call sites stay unresolved.",
        HEADLINE_NOTE,
    ],
}


N["pviz"] = {
    "description": "PViz itself: the full product, including the analysis engine",
    "selection": "release candidate commit (wider call resolution, self-contained bundles); scope: backend/ including the analysis engine (pviz_engine/: analyzer, slicer and language helpers) without .env files, and frontend/ without public/, content/ and env files. The repository's tests, development tooling and end-to-end harnesses (tests/, dev/, e2e/) are left out: they contain small sample projects in other languages",
    "insight": "A self-analysis of the whole product at the release candidate: the hosted service and the analysis engine behind every demo on this site. {{R.nodes}} files and {{R.sloc}} source lines. Shown as metrics only.",
    "findings": [
        ["finding", "What was analyzed",
         "`backend/` with the analysis engine, and `frontend/` (without public assets and blog content): {{R.nodes}} files and {{R.sloc}} source lines. The analysis engine (analyzer, slicer and the language helpers) accounts for {{x.engine_sloc}} of them ({{x.engine_pct}}%)."],
        ["finding", "Frameworks",
         "Detected: {{x.frameworks_exact}}. The analyzer lists {{x.routes}} API route handlers and {{x.file_routes}} Next.js file routes."],
        ["finding", "Cycles",
         "{{R.cycle_groups}} cycle groups; the largest has {{R.largest}} files."],
        ["limitation", "Uncertain framework detections",
         "The analyzer also reports Starlette, Tokio, JUnit (`junit5`) and Spring Web, with ambiguous evidence. Starlette is listed in `requirements.txt` as a dependency of FastAPI and is not used directly. Tokio is a false detection: the Rust parser helper only searches source text for the string `#[tokio::test]` and does not use Tokio. JUnit is the test framework of the Kotlin parser helper's fixture tests, and Spring Web comes from one of those tests, whose input is Kotlin source that imports Spring's annotations; the helper itself uses neither."],
    ],
    "limitations": [
        "The bundle for this analysis is not published.",
    ],
}
