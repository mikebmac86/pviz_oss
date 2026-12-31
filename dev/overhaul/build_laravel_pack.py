# SPDX-License-Identifier: AGPL-3.0-only
"""Build the Laravel API pack: the names a class inherits from the framework classes its lineage ends in (Eloquent Model, Controller, Command,
..., with their traits and parents), the names the Eloquent / query-builder / collection objects of a call chain answer, and the facades'
(accuracy overhaul L2 for Laravel apps).

    python dev/overhaul/build_laravel_pack.py OUT.json FRAMEWORK_DIR [CARBON_DIR]

CARBON_DIR (optional) is the unpacked nesbot/carbon package (src/Carbon/...): Laravel's date objects (`Illuminate\\Support\\Carbon` extends it);
its classes join the fluent `self_api` and the `date` family.

FRAMEWORK_DIR is the unpacked laravel/framework package (src/Illuminate/...). Reads the source as text only: public methods (a `private` /
`protected` method is left out) of a class, its parent classes, interfaces and the traits it uses, resolved through the file's `use` imports.
Nothing here touches the network and no framework code runs.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

NS = re.compile(r"^namespace\s+([\w\\]+)\s*;", re.M)
USE_IMPORT = re.compile(r"^use\s+([\w\\]+?)(?:\s+as\s+(\w+))?\s*;", re.M)
DECL = re.compile(r"^(?:(?:abstract|final|readonly)\s+)*(class|interface|trait|enum)\s+(\w+)([^{]*)\{", re.M)
METHOD = re.compile(r"^(?:    |\t)((?:(?:public|protected|private|static|abstract|final)\s+)*)function\s+&?(\w+)\s*\(", re.M)
DOC_METHOD = re.compile(r"^\s*\*\s*@method\s+(?:static\s+)?[^\s(]+\s+(\w+)\s*\(", re.M)
DOC_SELF_METHOD = re.compile(r"^\s*\*\s*@method\s+(?:static\s+)?(?:\$this|static|self)\s+(\w+)\s*\(", re.M)   # `@method $this addDays(..)`
SELF_SIG = re.compile(r"\)\s*:\s*\??(?:static|self)\b")
SELF_DOC = re.compile(r"@return\s+(?:\$this|static|self)\b")
TRAIT_USE = re.compile(r"^(?:    |\t)use\s+([\w\\,\s]+?)\s*(?:;|\{)", re.M)

CLASSES = [  # framework classes / traits an application's class names in `extends` / `uses`
    "Illuminate\\Database\\Eloquent\\Model",
    "Illuminate\\Database\\Eloquent\\Relations\\Pivot",
    "Illuminate\\Foundation\\Auth\\User",
    "Illuminate\\Routing\\Controller",
    "Illuminate\\Console\\Command",
    "Illuminate\\Support\\ServiceProvider",
    "Illuminate\\Database\\Migrations\\Migration",
    "Illuminate\\Database\\Seeder",
    "Illuminate\\Mail\\Mailable",
    "Illuminate\\Notifications\\Notification",
    "Illuminate\\Foundation\\Http\\FormRequest",
    "Illuminate\\Foundation\\Bus\\DispatchesJobs",
    "Illuminate\\Foundation\\Validation\\ValidatesRequests",
    "Illuminate\\Foundation\\Auth\\Access\\AuthorizesRequests",
    "Illuminate\\Database\\Eloquent\\SoftDeletes",
    "Illuminate\\Database\\Eloquent\\Factories\\HasFactory",
    "Illuminate\\Notifications\\Notifiable",
    "Illuminate\\Queue\\SerializesModels",
    "Illuminate\\Foundation\\Bus\\Dispatchable",
    "Illuminate\\Queue\\InteractsWithQueue",
    "Illuminate\\Bus\\Queueable",
    "Illuminate\\Foundation\\Testing\\TestCase",
]
BUILDERS = [  # what a chain from a model answers: Eloquent builder, query builder, collections, relations
    "Illuminate\\Database\\Eloquent\\Builder",
    "Illuminate\\Database\\Query\\Builder",
    "Illuminate\\Database\\Eloquent\\Collection",
    "Illuminate\\Support\\Collection",
    "Illuminate\\Database\\Eloquent\\Relations\\Relation",
    "Illuminate\\Database\\Eloquent\\Relations\\HasOneOrMany",
    "Illuminate\\Database\\Eloquent\\Relations\\BelongsToMany",
    "Illuminate\\Database\\Eloquent\\Relations\\BelongsTo",
    "Illuminate\\Database\\Eloquent\\Relations\\MorphTo",
    "Illuminate\\Pagination\\LengthAwarePaginator",
    "Illuminate\\Pagination\\Paginator",
]
FACADES = {  # facade -> the classes its static calls reach (and what those return)
    "Illuminate\\Support\\Facades\\DB": ["Illuminate\\Database\\DatabaseManager", "Illuminate\\Database\\Connection",
                                         "Illuminate\\Database\\Query\\Builder", "Illuminate\\Support\\Collection"],
    "Illuminate\\Support\\Facades\\Schema": ["Illuminate\\Database\\Schema\\Builder", "Illuminate\\Database\\Schema\\Blueprint"],
}


def index(src: Path) -> dict:
    decls: dict = {}
    for f in sorted(src.rglob("*.php")):
        text = f.read_text(encoding="utf-8", errors="ignore")
        m = NS.search(text)
        ns = m.group(1) if m else ""
        imports = {}
        for um in USE_IMPORT.finditer(text):
            full = um.group(1)
            imports[um.group(2) or full.rsplit("\\", 1)[-1]] = full

        def resolve(name: str) -> str:
            name = name.strip()
            if name.startswith("\\"):
                return name[1:]
            head = name.split("\\", 1)[0]
            if head in imports:
                return imports[head] + name[len(head):]
            return (ns + "\\" + name) if ns else name

        for dm in DECL.finditer(text):
            kind, name, rest = dm.group(1), dm.group(2), dm.group(3)
            fq = (ns + "\\" + name) if ns else name
            parents: list = []
            em = re.search(r"\bextends\s+([\w\\,\s]+?)(?:\s+implements\b|$)", rest.strip())
            if em:
                parents += [resolve(p) for p in em.group(1).split(",") if p.strip()]
            im = re.search(r"\bimplements\s+([\w\\,\s]+)", rest)
            if im:
                parents += [resolve(p) for p in im.group(1).split(",") if p.strip()]
            body = text[dm.end():]
            methods, selfs = set(), set()
            for mm in METHOD.finditer(body):
                mods = mm.group(1).split()
                if "private" in mods or "protected" in mods:
                    continue
                methods.add(mm.group(2))
                # returns the object itself: `): static` / `): self`, or a docblock right above saying `@return $this` / `static`
                brace = body.find("{", mm.end())
                semi = body.find(";", mm.end())
                sig = body[mm.end(): min(x for x in (brace, semi, len(body)) if x >= 0)]
                above = body[:mm.start()].rstrip()
                doc_above = above[above.rfind("/**"):] if above.endswith("*/") else ""
                if SELF_SIG.search(sig) or SELF_DOC.search(doc_above):
                    selfs.add(mm.group(2))
            for tm in TRAIT_USE.finditer(body):
                for t in tm.group(1).replace("\n", " ").split(","):
                    if t.strip():
                        parents.append(resolve(t))
            # `@method $this nullable(...)` tags: the fluent column / facade methods exist only as documentation
            doc = text[:dm.start()]
            doc = doc[doc.rfind("/**"):] if "/**" in doc else ""
            methods |= set(DOC_METHOD.findall(doc))
            selfs |= set(DOC_SELF_METHOD.findall(doc))
            decls[fq] = {"parents": parents, "methods": methods, "kind": kind, "self": selfs}
    return decls


def names(decls: dict, fq: str, seen=None, key: str = "methods") -> set:
    seen = seen if seen is not None else set()
    if fq in seen or fq not in decls:
        return set()
    seen.add(fq)
    out = set(decls[fq][key])
    for p in decls[fq]["parents"]:
        out |= names(decls, p, seen, key)
    return out


BS = chr(92)   # classes are written as slash paths below


def fq(path: str) -> str:
    return "Illuminate" + BS + path.replace("/", BS)


FAMILIES = {
    # chains that start on one of these framework objects and go through names of the family stay in the framework (accuracy overhaul).
    # A name that returns the application's own class or anything (`app()->make(X)`, `->user()`) is listed as `exclude`: it is the
    # framework's call when it comes last (pack: `terminal`), but no call after it is.
    "schema": {
        "classes": [fq(x) for x in ("Database/Schema/Blueprint", "Database/Schema/ColumnDefinition", "Database/Schema/ForeignKeyDefinition",
                                    "Database/Schema/IndexDefinition", "Database/Schema/ForeignIdColumnDefinition", "Support/Fluent")],
        "types": [fq("Database/Schema/Blueprint")], "facades": [], "functions": [], "exclude": [],
    },
    "http": {
        "classes": [fq(x) for x in ("Http/Request", "Session/Store", "Routing/Redirector", "Http/RedirectResponse", "Routing/ResponseFactory",
                                    "Http/Response", "Http/JsonResponse", "Routing/UrlGenerator", "View/Factory", "View/View")],
        "types": [fq(x) for x in ("Http/Request", "Http/RedirectResponse", "Http/Response", "Http/JsonResponse")],
        "facades": [fq("Support/Facades/" + n) for n in ("Redirect", "Response", "Session", "URL", "View", "Request")],
        "functions": ["redirect", "response", "view", "session", "request", "url", "back"],
        "exclude": ["user", "route", "make", "resolve"],     # return an application class, a bound model, or anything
    },
    "auth": {
        "classes": [fq(x) for x in ("Auth/AuthManager", "Auth/SessionGuard")],
        "types": [], "facades": [fq("Support/Facades/Auth")], "functions": ["auth"],
        # return the application's user (or its provider): the framework's call, but nothing after it is
        "exclude": ["user", "authenticate", "getUser", "loginUsingId", "onceUsingId", "getLastAttempted", "getProvider",
                    "createUserProvider", "provider"],
    },
    "container": {
        # `app()` / `resolve()` without arguments is the application: its calls are the framework's; what `make` returns is anything
        # (`app()->make(X::class)` / `app(X::class)` is typed X by the extractor instead)
        "classes": [fq("Foundation/Application")], "types": [], "facades": [fq("Support/Facades/App")], "functions": ["app", "resolve"],
        "exclude": "*",
    },
    "date": {
        # Laravel's `now()` / `today()` and the Carbon date objects (needs CARBON_DIR): `now()->subDays(3)->toDateTimeString()`
        "classes": [fq("Support/Carbon")], "types": [], "facades": [fq("Support/Facades/Date")], "functions": ["now", "today"],
        "exclude": [], "needs": "Carbon" + BS + "Carbon",
    },
    "testing": {
        # a repository test class whose lineage ends in the framework's TestCase: its HTTP verbs / `actingAs` / `withHeaders` return the test
        # case itself or the response (`TestResponse`, with its assert* names); `roots` names the framework classes that give a repository
        # class the family.
        "classes": [fq(x) for x in ("Foundation/Testing/TestCase", "Testing/TestResponse")],
        "types": [fq("Testing/TestResponse")], "facades": [], "functions": [], "exclude": [],
        "roots": [fq("Foundation/Testing/TestCase")],
    },
}


def aliases(src: Path) -> dict:
    """Facade::defaultAliases(): alias -> class, resolved through Facade.php's namespace and imports."""
    text = (src / "Support" / "Facades" / "Facade.php").read_text(encoding="utf-8", errors="ignore")
    imports = {(m.group(2) or m.group(1).rsplit(BS, 1)[-1]): m.group(1) for m in USE_IMPORT.finditer(text)}
    start = text.find("function defaultAliases")
    if start < 0:
        raise SystemExit("Facade::defaultAliases not found")
    body = text[start: text.find("]);", start)]
    out = {}
    for m in re.finditer(r"'(\w+)'\s*=>\s*([\w" + BS * 2 + r"]+)::class", body):
        cls = m.group(2)
        out[m.group(1)] = cls.lstrip(BS) if cls.startswith(BS) else imports.get(cls, fq("Support/Facades/" + cls))
    return dict(sorted(out.items()))


def clean(ns: set) -> list:
    return sorted(n for n in ns if not n.startswith("__") or n == "__construct")


def main() -> int:
    out, root = Path(sys.argv[1]), Path(sys.argv[2])
    src = next((p for p in (root / "src" / "Illuminate", root / "Illuminate") if p.is_dir()), None)
    if src is None:
        raise SystemExit(f"no src/Illuminate under {root}")
    decls = index(src)
    carbon = Path(sys.argv[3]) / "src" / "Carbon" if len(sys.argv) > 3 else None
    if carbon is not None:
        if not carbon.is_dir():
            raise SystemExit(f"no src/Carbon under {sys.argv[3]}")
        decls.update(index(carbon))
    missing = [c for c in CLASSES + BUILDERS if c not in decls]
    if missing:
        raise SystemExit(f"classes not found in the framework source: {missing}")
    classes = {c: clean(names(decls, c)) for c in CLASSES}
    chain = set()
    for b in BUILDERS:
        chain |= names(decls, b)
    chain |= names(decls, "Illuminate\\Database\\Eloquent\\Model")
    model_forwarded = set()
    for b in BUILDERS[:3]:
        model_forwarded |= names(decls, b)
    classes["Illuminate\\Database\\Eloquent\\Model"] = clean(set(classes["Illuminate\\Database\\Eloquent\\Model"]) | model_forwarded)
    facades = {}
    for fac, srcs in FACADES.items():
        s: set = set()
        for c in srcs:
            if c in decls:
                s |= names(decls, c)
        facades[fac] = clean(s)
    families = {}
    for fam, spec in FAMILIES.items():
        if spec.get("needs") and spec["needs"] not in decls:
            continue                     # a family whose package was not given (the date family without CARBON_DIR)
        s: set = set()
        for c in spec["classes"]:
            if c not in decls:
                raise SystemExit(f"family {fam}: class not found in the framework source: {c}")
            s |= names(decls, c)
        excl = s if spec["exclude"] == "*" else set(spec["exclude"]) & s
        families[fam] = {"names": clean(s - excl), "types": spec["types"], "facades": spec["facades"], "functions": spec["functions"],
                          # answered by the family's objects, but return something else: only as the last call of a chain
                          "terminal": clean(excl),
                          "roots": spec.get("roots", []),
                          # the root classes' methods that return the object itself (`actingAs`: `@return $this`)
                          "self_names": clean(set().union(*(names(decls, r, key="self") for r in spec.get("roots", []))))}
    pack = {
        "_comment": "Names the Laravel framework answers (accuracy overhaul L2). Built by dev/overhaul/build_laravel_pack.py from the "
                    "unpacked laravel/framework source; see provenance.",
        "classes": classes,
        "model_chain": clean(chain),
        "facades": facades,
        "families": families,
        "dynamic_prefixes": ["where"],
        # what `Model::factory()` returns answers (a repository factory's own state methods are not here)
        "factory": clean(names(decls, fq("Database/Eloquent/Factories/Factory"))),
        # the global class aliases an application may name without importing (`use DB;`, `\Auth::user()`): Facade::defaultAliases()
        "aliases": aliases(src),
        # per framework class, the public methods that return the object itself (`MailMessage::line`: `@return $this`): a typed chain that
        # left the repository on one of these classes keeps its class through them
        "self_api": {c: sorted(v) for c in sorted(decls) if (v := names(decls, c, key="self"))},
    }
    out.write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"laravel pack: {len(classes)} classes, {len(pack['model_chain'])} chain names, {len(facades)} facades -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
