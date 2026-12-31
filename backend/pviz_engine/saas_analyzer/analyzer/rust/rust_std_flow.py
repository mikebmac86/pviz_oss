# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/rust/rust_std_flow.py
"""Values that flow through std calls (accuracy overhaul phase 1: L4 rules on top of the L2 std pack).

`build_rust_call_graph` knows a receiver's WRITTEN type in a few places (a parameter, a struct field, a CONST, a
local's written type, a resolved fn's declared return type). When that type is a std type, this module answers,
from the std signature pack (`std_pack`):

  * the method is std's: the call is EXTERNAL (`rust_std_method_call`) and its RESULT type is known
    (`v.iter()` -> `core::slice::iter::Iter<T>`, `m.lock()` -> `LockResult<MutexGuard<T>>`), so the next link of
    a chain -- `.unwrap()`, then `.run()` -- resolves on it;
  * the type derefs to a repository type (`Arc<Foo>`, `MutexGuard<Foo>`, `Pin<&mut Self>`, `Box<Foo>`): the
    method is looked up on that type by the caller's own rules (`rust_std_deref_receiver_call` when it resolves).

Types are `std_pack.Ty`; std heads are pack ids, repository heads keep the text the repository wrote (resolved in
the scope of the file that wrote them), generic parameters stay as written and mean "unknown". Without a pack
nothing here applies.
"""
from __future__ import annotations

from typing import Callable, Optional, Tuple

from analyzer.rust.std_pack import PRIMITIVES, StdPack, Ty, parse_type

STD_METHOD = "rust_std_method_call"
DEP_METHOD = "rust_dependency_method_call"   # the method is declared by a fetched dependency crate's pack
STD_DEREF = "rust_std_deref_receiver_call"
_RESULT_LIKE = ("core::result::Result", "core::option::Option")
_OPAQUE = ("[]", "()", "impl", "<proj>", "?")


class StdFlow:
    def __init__(self, pack: StdPack) -> None:
        self.pack = pack

    def to_ty(self, text: str, is_repo_head: Callable[[str], bool]) -> Optional[Ty]:
        """A type the repository wrote, with std names mapped to pack ids (repository names kept as written)."""
        ty = parse_type(text)
        return self._norm(ty, is_repo_head) if ty is not None else None

    def _norm(self, ty: Ty, is_repo_head: Callable[[str], bool]) -> Ty:
        head, args, assoc = ty
        if head == "impl" and args:
            inner = args[0]
            sid = self.pack.std_id(inner[0]) if not is_repo_head(inner[0]) else None
            args = ((sid or inner[0], inner[1], inner[2]),)
        elif head not in _OPAQUE and head not in PRIMITIVES and not is_repo_head(head):
            head = self.pack.std_id(head) or head
        return (
            head,
            tuple(self._norm(a, is_repo_head) for a in args),
            tuple((k, self._norm(v, is_repo_head)) for k, v in assoc),
        )

    def is_std(self, ty: Ty) -> bool:
        return self.pack.is_std_head(ty[0]) or (ty[0] == "impl" and bool(ty[1]) and ty[1][0][0] in self.pack.traits)

    def std_method(self, ty: Ty, method: str, repo_trait_may_apply: Callable[[Optional[str], str], bool]
                   ) -> Optional[Tuple[Optional[Ty], str]]:
        """(result type or None, declaring type / trait id) when `method` on a value of std type `ty` is std's."""
        if not self.is_std(ty):
            return None
        hit = self.pack.method(ty, method)
        if hit is None:
            return None
        on = hit[2]
        key = "[]" if on[0] == "[]" else on[0].rsplit("::", 1)[-1]
        if repo_trait_may_apply(key, method) or repo_trait_may_apply(ty[0].rsplit("::", 1)[-1], method):
            return None  # a trait of the repository may be implemented for this std type and declare the name
        ret = hit[1]
        if ret is not None and (ret[0] == "?" or self._unbound(ret)):
            ret = None
        return ret, hit[0]

    def unwrapped(self, ty: Ty) -> Optional[Ty]:
        """The `Ok` / `Some` value of a Result / Option (a link whose `?` the chain stripped)."""
        if ty[0] in _RESULT_LIKE and ty[1] and ty[1][0][0] != "?":
            return ty[1][0]
        return None

    def deref_repo(self, ty: Ty, is_repo_head: Callable[[str], bool]) -> Optional[Ty]:
        """The repository type `ty` auto-derefs to (`Arc<Foo>` -> Foo), when its chain reaches one."""
        for step in self.pack.deref_chain(ty):
            if step[0] not in _OPAQUE and not self.pack.is_std_head(step[0]) and is_repo_head(step[0]):
                return step
        return None

    @staticmethod
    def _unbound(ty: Ty) -> bool:
        # a single-letter / CamelCase head with no `::` the pack never declared is a method generic (`B`, `U`, `F`)
        return "::" not in ty[0] and ty[0] not in PRIMITIVES and ty[0] not in _OPAQUE and len(ty[0]) <= 2


def render_repo(ty: Ty) -> str:
    """A repository-headed Ty back to written text for the repository rules (`Foo`, `Foo<..>`)."""
    from analyzer.rust.std_pack import render
    return render(ty)
