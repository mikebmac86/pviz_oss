# SPDX-License-Identifier: AGPL-3.0-only
"""Build the Kotlin default-import type pack (accuracy overhaul L2 for Kotlin).

    python dev/overhaul/build_kotlin_default_pack.py OUT.json KOTLIN_CLASSES.txt JAVALANG_CLASSES.txt [JAR_SHA256]

KOTLIN_CLASSES.txt: `jar tf kotlin-stdlib-X.jar` lines `kotlin/Pair.class` ... (one per class). JAVALANG_CLASSES.txt:
`jimage list` of the JDK's java.base, lines `java/lang/Exception.class`. The pack holds the simple names of the types a
Kotlin file sees with no import (default imports: kotlin.*, kotlin.annotation.*, kotlin.collections.*, kotlin.comparisons.*,
kotlin.io.*, kotlin.jvm.*, kotlin.ranges.*, kotlin.sequences.*, kotlin.text.*, java.lang.*), so a constructor call
`ByteArray(8)` / `IllegalStateException("x")` / `ReplaceWith("..")` of such a name that no declaration of the repository
supplies reaches the standard library. The compiler-builtin types and the stdlib's typealiases are class-less in the jar and
are listed below (Kotlin language spec, "built-in types"; kotlin-stdlib TypeAliases.kt).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PACKAGES = ("kotlin", "kotlin/annotation", "kotlin/collections", "kotlin/comparisons", "kotlin/io", "kotlin/jvm",
            "kotlin/ranges", "kotlin/sequences", "kotlin/text")
BUILTIN = ["Any", "Array", "Boolean", "BooleanArray", "Byte", "ByteArray", "Char", "CharArray", "CharSequence", "Comparable",
           "Double", "DoubleArray", "Enum", "Float", "FloatArray", "Int", "IntArray", "Long", "LongArray", "Nothing",
           "Number", "Short", "ShortArray", "String", "Throwable", "Unit", "Annotation", "Function", "Iterable",
           "Iterator", "Collection", "List", "Set", "Map", "MutableIterable", "MutableIterator", "MutableCollection",
           "MutableList", "MutableSet", "MutableMap", "ListIterator", "MutableListIterator", "UByte", "UShort", "UInt",
           "ULong", "UByteArray", "UShortArray", "UIntArray", "ULongArray"]
TYPEALIASES = ["ArrayList", "HashMap", "HashSet", "LinkedHashMap", "LinkedHashSet", "RandomAccess", "StringBuilder",
               "Appendable", "CharacterCodingException", "Comparator", "NoSuchElementException",
               "ConcurrentModificationException", "Exception", "Error", "RuntimeException", "IllegalArgumentException",
               "IllegalStateException", "IndexOutOfBoundsException", "UnsupportedOperationException",
               "ArithmeticException", "NumberFormatException", "NullPointerException", "ClassCastException",
               "AssertionError"]
CLASS = re.compile(r"^([\w/]+)/(\w+)\.class$")


def main(argv: list[str]) -> int:
    out, kt, jl = Path(argv[1]), Path(argv[2]), Path(argv[3])
    names = set(BUILTIN) | set(TYPEALIASES)
    for line in kt.read_text(encoding="utf-8").splitlines():
        m = CLASS.match(line.strip() + ".class") if not line.strip().endswith(".class") else CLASS.match(line.strip())
        if m and m.group(1) in PACKAGES and not m.group(2).endswith("Kt") and "Kt__" not in m.group(2):
            names.add(m.group(2))
    for line in jl.read_text(encoding="utf-8").splitlines():
        m = CLASS.match(line.strip() + ".class") if not line.strip().endswith(".class") else CLASS.match(line.strip())
        if m and m.group(1) == "java/lang":
            names.add(m.group(2))
    pack = {"schema": "kotlin_default_imports@v1", "sources": [{"artifact": "org.jetbrains.kotlin:kotlin-stdlib",
                                                               "sha256": argv[4] if len(argv) > 4 else None},
                                                              {"module": "java.base", "package": "java.lang"}],
            "types": sorted(names)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(len(names), "types ->", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
