# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/go/go_stdlib_interface_policy.py
"""
Go well-known standard-library interface method policy (PVIZ-129, PASS-44).

Go methods such as `String() string`, `Error() string`, `ServeHTTP`,
`MarshalJSON` or `Len`/`Less`/`Swap` are typically invoked only by the
standard library through an interface value (fmt, net/http, encoding/json,
sort, ...), so no in-repository call site ever names them. Dead-code
analysis treats such a method as RUNTIME_HOOK evidence (suppressed with an
explicit reason) -- never as a call edge, and never as interface
satisfaction (no relation is created).

Policy (deliberately tight):

  * Only the standard-library interfaces listed in `GO_STDLIB_INTERFACES`.
    No third-party interface is ever guessed (yaml/protobuf/sql drivers from
    other modules are not listed), and nothing outside this table matches.
  * A method is protected only when its receiver type declares the
    interface's COMPLETE method set (sort.Interface = Len+Less+Swap,
    flag.Value = String+Set, ...), each by NAME plus full canonical
    SIGNATURE: the
    same canonical form go_interface_satisfaction.GoInterfaceModel uses for
    structural satisfaction (predeclared types normalized: byte->uint8,
    rune->int32, any->interface{}; imported types as `ext:<import
    path>.Name`). `String() int`, `Error(x int) string` or
    `ServeHTTP(w MyWriter, r *http.Request)` never match. A same-package type
    shadowing a predeclared name (`type error struct{}`) resolves to the
    package type, so it never matches either.
  * A method whose signature cannot be canonicalized exactly (unknown
    qualifier, dot-import, alias, type parameter) is UNKNOWN and never
    matches.
  * Methods must be declared directly on the receiver type (promoted
    methods are not considered) and exported (every listed method is);
    generic receivers are out of scope.

The table is the complete policy; extending it is a reviewed policy change.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from typing import Any, Dict, List, Mapping, Tuple

GO_STDLIB_INTERFACE_POLICY_VERSION = "go_stdlib_interface_policy@v1"

_EXT = "ext:"


def _t(path: str, name: str) -> str:
    return f"{_EXT}{path}.{name}"


def _sig(params: Tuple[str, ...], results: Tuple[str, ...]) -> str:
    return "func(" + ",".join(params) + ")(" + ",".join(results) + ")"


_ERR = "error"
_BYTES = "[]uint8"
_ANY = "interface{}"

_M = Tuple[str, Tuple[str, ...], Tuple[str, ...]]  # (name, params, results)

_ERROR_METHOD: _M = ("Error", (), ("string",))
_SORT_METHODS: Tuple[_M, ...] = (
    ("Len", (), ("int",)),
    ("Less", ("int", "int"), ("bool",)),
    ("Swap", ("int", "int"), ()),
)

# Interface -> its COMPLETE method set. A method is protected only when its
# receiver type declares every method of the interface with exactly these
# signatures (so `Set(string) error` alone is not a flag.Value, and `Len()
# int` alone is not a sort.Interface). Each interface is exported from the
# Go standard library and its implementations are invoked by the standard
# library itself through an interface value. The errors.Unwrap/Is/As
# protocols are listed with Error() because they are only consulted on
# error values.
GO_STDLIB_INTERFACES: Dict[str, Tuple[_M, ...]] = {
    # builtin / fmt
    "error": (_ERROR_METHOD,),
    "fmt.Stringer": (("String", (), ("string",)),),
    "fmt.GoStringer": (("GoString", (), ("string",)),),
    "fmt.Formatter": (("Format", (_t("fmt", "State"), "int32"), ()),),
    # errors
    "errors.Unwrap protocol": (_ERROR_METHOD, ("Unwrap", (), (_ERR,))),
    "errors.Unwrap protocol (multi)": (_ERROR_METHOD, ("Unwrap", (), ("[]error",))),
    "errors.Is protocol": (_ERROR_METHOD, ("Is", (_ERR,), ("bool",))),
    "errors.As protocol": (_ERROR_METHOD, ("As", (_ANY,), ("bool",))),
    # io
    "io.Reader": (("Read", (_BYTES,), ("int", _ERR)),),
    "io.Writer": (("Write", (_BYTES,), ("int", _ERR)),),
    "io.Closer": (("Close", (), (_ERR,)),),
    "io.Seeker": (("Seek", ("int64", "int"), ("int64", _ERR)),),
    "io.ReaderAt": (("ReadAt", (_BYTES, "int64"), ("int", _ERR)),),
    "io.WriterAt": (("WriteAt", (_BYTES, "int64"), ("int", _ERR)),),
    "io.ReaderFrom": (("ReadFrom", (_t("io", "Reader"),), ("int64", _ERR)),),
    "io.WriterTo": (("WriteTo", (_t("io", "Writer"),), ("int64", _ERR)),),
    "io.StringWriter": (("WriteString", ("string",), ("int", _ERR)),),
    "io.ByteReader": (("ReadByte", (), ("uint8", _ERR)),),
    "io.ByteWriter": (("WriteByte", ("uint8",), (_ERR,)),),
    "io.RuneReader": (("ReadRune", (), ("int32", "int", _ERR)),),
    # net/http
    "net/http.Handler": (
        ("ServeHTTP", (_t("net/http", "ResponseWriter"), "*" + _t("net/http", "Request")), ()),
    ),
    "net/http.RoundTripper": (
        ("RoundTrip", ("*" + _t("net/http", "Request"),), ("*" + _t("net/http", "Response"), _ERR)),
    ),
    # encoding, encoding/json, encoding/xml
    "encoding/json.Marshaler": (("MarshalJSON", (), (_BYTES, _ERR)),),
    "encoding/json.Unmarshaler": (("UnmarshalJSON", (_BYTES,), (_ERR,)),),
    "encoding.TextMarshaler": (("MarshalText", (), (_BYTES, _ERR)),),
    "encoding.TextUnmarshaler": (("UnmarshalText", (_BYTES,), (_ERR,)),),
    "encoding.BinaryMarshaler": (("MarshalBinary", (), (_BYTES, _ERR)),),
    "encoding.BinaryUnmarshaler": (("UnmarshalBinary", (_BYTES,), (_ERR,)),),
    "encoding/xml.Marshaler": (
        ("MarshalXML", ("*" + _t("encoding/xml", "Encoder"), _t("encoding/xml", "StartElement")), (_ERR,)),
    ),
    "encoding/xml.Unmarshaler": (
        ("UnmarshalXML", ("*" + _t("encoding/xml", "Decoder"), _t("encoding/xml", "StartElement")), (_ERR,)),
    ),
    # sort / container/heap
    "sort.Interface": _SORT_METHODS,
    "container/heap.Interface": _SORT_METHODS + (
        ("Push", (_ANY,), ()),
        ("Pop", (), (_ANY,)),
    ),
    # flag
    "flag.Value": (("String", (), ("string",)), ("Set", ("string",), (_ERR,))),
    # database/sql, database/sql/driver
    "database/sql.Scanner": (("Scan", (_ANY,), (_ERR,)),),
    "database/sql/driver.Valuer": (("Value", (), (_t("database/sql/driver", "Value"), _ERR)),),
}


def _canonical_set(methods: Tuple[_M, ...]) -> Tuple[Tuple[str, str], ...]:
    return tuple(sorted((name, _sig(params, results)) for name, params, results in methods))


_POLICY_SETS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    iface: _canonical_set(methods) for iface, methods in GO_STDLIB_INTERFACES.items()
}


def stdlib_interfaces_satisfied(declared: Mapping[str, str]) -> Dict[str, Tuple[str, ...]]:
    """`declared` maps method name -> canonical signature for ONE receiver
    type. Returns method name -> sorted stdlib interfaces whose complete
    method set the type declares with exactly matching signatures."""
    out: Dict[str, List[str]] = {}
    for iface, required in _POLICY_SETS.items():
        if all(declared.get(name) == sig for name, sig in required):
            for name, _ in required:
                out.setdefault(name, []).append(iface)
    return {k: tuple(sorted(v)) for k, v in out.items()}


def stdlib_interface_methods(model: Any) -> List[Dict[str, Any]]:
    """Every concrete method in the interface model protected by the policy.
    `model` is a go_interface_satisfaction.GoInterfaceModel; methods are
    read through its own identity/canonical-signature machinery (no second
    resolution scheme). A receiver type with two declarations of one method
    name (build-tag variants) whose signatures differ is not protected for
    that name. Sorted, one record per protected declaration."""
    out: List[Dict[str, Any]] = []
    methods: Mapping[str, Mapping[str, Any]] = getattr(model, "_methods", {}) or {}
    for pkg_key in sorted(methods):
        for recv in sorted(methods[pkg_key]):
            declared: Dict[str, str] = {}
            conflicted = set()
            decls: List[Tuple[str, Mapping[str, Any], str]] = []
            for rel_file, ms in methods[pkg_key][recv]:
                name = str(ms.get("name") or "")
                if not name[:1].isupper() or ms.get("recv_generic"):
                    continue
                canon = model.canonical_signature(rel_file, ms.get("sig"))
                if canon is None:
                    conflicted.add(name)
                    continue
                if declared.get(name, canon) != canon:
                    conflicted.add(name)
                declared[name] = canon
                decls.append((rel_file, ms, canon))
            for name in conflicted:
                declared.pop(name, None)
            satisfied = stdlib_interfaces_satisfied(declared)
            for rel_file, ms, canon in decls:
                name = str(ms.get("name") or "")
                ifaces = satisfied.get(name)
                if not ifaces:
                    continue
                try:
                    line = int(ms.get("line") or 0)
                except (TypeError, ValueError) as _exc:
                    swallowed("analyzer/go/go_stdlib_interface_policy:stdlib_interface_methods", _exc)
                    line = 0
                out.append({
                    "file": rel_file,
                    "owner": str(recv),
                    "method": name,
                    "line": line,
                    "signature": canon,
                    "interfaces": list(ifaces),
                })
    out.sort(key=lambda r: (r["file"], r["owner"], r["method"], r["line"]))
    return out
