# SPDX-License-Identifier: AGPL-3.0-only
"""Build the PHPUnit API name pack (accuracy overhaul L2 for PHP test code).

    python dev/overhaul/build_php_test_pack.py OUT.json LABEL=DIR [LABEL=DIR ...]

Each DIR is an unpacked `composer create-project phpunit/phpunit:X.Y.Z` tree (the version is read from its
src/Runner/Version.php). The pack holds the public method names of the classes a test calls into: TestCase, Assert
and everything under Framework/MockObject. The union over the given versions is written, so a repository on PHPUnit 9
and one on 12 are both covered. Source trees are fetched by the caller; nothing here touches the network.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PUBLIC = re.compile(r"public\s+(?:static\s+)?function\s+&?(\w+)")
VERSION = re.compile(r"VersionId\('([0-9]+\.[0-9]+\.[0-9]+)'")


def names_of(tree: Path) -> set[str]:
    base = tree / "src" / "Framework"
    files = [base / "TestCase.php", base / "Assert.php", *sorted((base / "MockObject").rglob("*.php"))]
    out: set[str] = set()
    for f in files:
        if f.is_file():
            out.update(PUBLIC.findall(f.read_text(encoding="utf-8", errors="ignore")))
    return {n for n in out if not n.startswith("__")}


# test libraries next to the framework (`lib:PACKAGE=DIR`): the files of their public API a test calls into. A library's names apply only in a
# repository that declares that package (packs: `libraries`).
LIBRARIES = {
    "mockery/mockery": ["library/Mockery.php"] + [f"library/Mockery/{n}.php" for n in (
        "Expectation", "ExpectationInterface", "CompositeExpectation", "MockInterface", "LegacyMockInterface", "HigherOrderMessage",
        "ExpectsHigherOrderMessage", "VerificationExpectation", "Mock")],
    # `$this->withHtml($resp)->assertElementContains(..)` (the TestsHtml trait and the HtmlTest it returns)
    "ssddanbrown/asserthtml": ["src/HtmlTest.php", "src/TestsHtml.php"],
}


def lib_names(package: str, tree: Path) -> set[str]:
    out: set[str] = set()
    for rel in LIBRARIES[package]:
        f = tree / rel
        if not f.is_file():
            raise SystemExit(f"{package}: {rel} not found under {tree}")
        out.update(PUBLIC.findall(f.read_text(encoding="utf-8", errors="ignore")))
    return {n for n in out if not n.startswith("__")}


def main(argv: list[str]) -> int:
    out = Path(argv[1])
    sources, names, libraries = [], set(), {}
    for spec in argv[2:]:
        label, _, d = spec.partition("=")
        tree = Path(d)
        if label.startswith("lib:"):
            pkg = label[4:]
            if pkg not in LIBRARIES:
                raise SystemExit(f"unknown test library {pkg!r} (known: {sorted(LIBRARIES)})")
            libraries[pkg] = sorted(lib_names(pkg, tree))
            ver = tree.name.rsplit("-", 1)[-1]
            sources.append({"package": pkg, "version": ver})
            continue
        m = VERSION.search((tree / "src" / "Runner" / "Version.php").read_text(encoding="utf-8"))
        sources.append({"package": "phpunit/phpunit", "version": m.group(1) if m else "unknown"})
        names |= names_of(tree)
    pack = {"schema": "php_test_pack@v1", "framework": "phpunit", "sources": sorted(sources, key=lambda s: (s["package"], s["version"])),
            "names": sorted(names), "libraries": libraries}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(names)} names from {len(sources)} versions -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
