#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Collect the license and notice files of the jars a Gradle helper ships (backend/Dockerfile, build stages).

usage: collect_jar_licenses.py JAR_LIST OUT_DIR

JAR_LIST is a text file with one jar path per line (the helper's runtime classpath). For each jar this writes, under
OUT_DIR/<jar name>/, every LICENSE / NOTICE / COPYING file found inside the jar, and the dependency's .pom file from
the Gradle cache when there is one (it names the license the artifact is published under, for jars that carry no
license file of their own). It writes OUT_DIR/JARS.txt listing every jar with what was found, and exits 1 if a jar
has neither a license file nor a pom, so that a dependency nobody can attribute fails the image build.
"""
import re
import sys
import zipfile
from pathlib import Path

WANTED = re.compile(r"(^|/)(META-INF/)?(LICEN[SC]E|NOTICE|COPYING)[^/]*$", re.IGNORECASE)


def poms_for(jar: Path):
    """Gradle cache layout: .../files-2.1/<group>/<artifact>/<version>/<hash>/<file>; the pom sits in a sibling hash dir."""
    version_dir = jar.parent.parent
    if version_dir.parent.parent.name == "files-2.1" or version_dir.parent.parent.parent.name == "files-2.1":
        return sorted(version_dir.glob("*/*.pom"))
    return []


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    jars = [Path(line.strip()) for line in Path(argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    out = Path(argv[2])
    out.mkdir(parents=True, exist_ok=True)
    summary, missing = [], []
    for jar in sorted(set(jars)):
        if not jar.is_file():
            continue
        dest = out / jar.stem
        found = []
        with zipfile.ZipFile(jar) as zf:
            for name in zf.namelist():
                if name.endswith("/") or not WANTED.search(name):
                    continue
                dest.mkdir(parents=True, exist_ok=True)
                target = dest / name.replace("/", "_")
                target.write_bytes(zf.read(name))
                found.append(name)
        poms = poms_for(jar)
        for pom in poms[:1]:
            dest.mkdir(parents=True, exist_ok=True)
            (dest / pom.name).write_bytes(pom.read_bytes())
            found.append(pom.name)
        summary.append(f"{jar.name}: {', '.join(found) if found else 'NOTHING FOUND'}")
        if not found:
            missing.append(jar.name)
    (out / "JARS.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    if missing:
        print("no license file or pom for: " + ", ".join(missing), file=sys.stderr)
        return 1
    print(f"collected license files for {len(summary)} jars")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
