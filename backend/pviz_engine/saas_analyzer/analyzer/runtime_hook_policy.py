# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/runtime_hook_policy.py
from __future__ import annotations

"""
PVIZ-050 (PASS-17): cross-language (non-Python) runtime-hook evidence
policy.

Python's own decorator/dunder runtime-hook recognition lives in
analyzer/dead_code.py::_runtime_hook_reason and is untouched by this module.
This module is the companion policy for the OTHER languages that now carry
exact-owner-qualified declaration metadata via analyzer_store/method_
ownership.py (PVIZ-051 ownership join + PVIZ-050 PASS-17 metadata
extension):

    language          metadata_kind   source
    ----------------  --------------  ------------------------------------
    java              annotation      JavaParsedFile.method_decls[].annotations
    kotlin            annotation      KotlinFunction.annotations (is_member only)
    rust              attribute       RustImpl.methods_rich[].attrs
    typescript_javascript  decorator  class method `decorator` siblings
    typescript_javascript  accessor   get/set keyword token on method_definition
    go                (none)          Go has no decorator/annotation syntax;
                                      intentionally NOT modeled here (see
                                      RUNTIME_METADATA_BASELINE.md)
    ruby              rails_dsl       PASS-66 (PVIZ-065): DSL verbs that
                                      register the EXACT method identity
                                      resolved through Ruby ancestry
                                      (analyzer/ruby/ruby_ancestry.py::
                                      ruby_rails_hook_metadata)

Every table below is matched on the metadata's own LEAF name (the simple
annotation/attribute/decorator identifier, already stripped of any package/
path qualifier by the per-language builder) - never a substring/fuzzy match,
and never on the method's own name. An unrecognized name returns None: it
remains a dead-code candidate, it is not silently treated as "used". This
mirrors the exact risk profile of the existing Python decorator-leaf tables
in analyzer/dead_code.py (_ROUTE_DECORATOR_LEAVES et al.) and is
deliberately small/test-pinned per the PASS-17 scoping rules (do not expand
into PVIZ-014 broad framework semantics).
"""

from typing import Mapping, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Java / Kotlin: annotation leaf names recognized as runtime-use evidence.
#
# Scope note: @Override is deliberately NOT in this table. Its presence is
# POLYMORPHIC evidence (the method satisfies a supertype contract), not
# runtime-hook evidence that the framework calls it out-of-band - conflating
# the two would blanket-suppress every overridden method regardless of
# whether it has any real caller, which PASS-17 explicitly prohibits.
# ---------------------------------------------------------------------------
_JAVA_KOTLIN_LIFECYCLE_ANNOTATIONS = {
    "PostConstruct": "container lifecycle hook (@PostConstruct) - invoked by the DI container after construction, not by a statically observed call",
    "PreDestroy": "container lifecycle hook (@PreDestroy) - invoked by the DI container before destruction, not by a statically observed call",
}
_JAVA_KOTLIN_SCHEDULING_ANNOTATIONS = {
    "Scheduled": "scheduled-task annotation (@Scheduled) - invoked by the scheduler, not by a statically observed call",
}
_JAVA_KOTLIN_MESSAGING_ANNOTATIONS = {
    "KafkaListener": "message-listener annotation (@KafkaListener) - invoked when a message arrives on the subscribed topic, not by a statically observed call",
    "RabbitListener": "message-listener annotation (@RabbitListener) - invoked when a message arrives on the subscribed queue, not by a statically observed call",
    "EventListener": "event-listener annotation (@EventListener) - invoked when the matching event is published, not by a statically observed call",
}

_JAVA_KOTLIN_ANNOTATION_POLICY: Mapping[str, str] = {
    **_JAVA_KOTLIN_LIFECYCLE_ANNOTATIONS,
    **_JAVA_KOTLIN_SCHEDULING_ANNOTATIONS,
    **_JAVA_KOTLIN_MESSAGING_ANNOTATIONS,
}

# ---------------------------------------------------------------------------
# Rust: attribute leaf names recognized as runtime-use evidence.
#
# `no_mangle`/`wasm_bindgen` mark a function as linked/called across an FFI
# or wasm boundary the Rust compiler itself cannot see a caller for - this is
# the strongest possible "used externally" evidence available statically.
# `get`/`post`/`put`/`delete`/`patch`/`route` mirror the same web-framework
# route-registration convention already recognized for Python
# (analyzer/dead_code.py::_ROUTE_DECORATOR_LEAVES), applied to the
# actix-web/warp/rocket-style `#[get("/path")]` macro-attribute convention.
# ---------------------------------------------------------------------------
_RUST_FFI_ATTRIBUTES = {
    "no_mangle": "FFI export attribute (#[no_mangle]) - callable from outside this crate via its stable symbol name, not by a statically observed call",
    "wasm_bindgen": "wasm-bindgen export attribute (#[wasm_bindgen]) - callable from JavaScript across the wasm boundary, not by a statically observed call",
}
_RUST_ROUTE_ATTRIBUTES = {
    name: f"web-route attribute macro (#[{name}(...)]) - handler is invoked by the framework's router, not by a statically observed call"
    for name in ("get", "post", "put", "delete", "patch", "route")
}

_RUST_ATTRIBUTE_POLICY: Mapping[str, str] = {
    **_RUST_FFI_ATTRIBUTES,
    **_RUST_ROUTE_ATTRIBUTES,
}

# ---------------------------------------------------------------------------
# TypeScript / JavaScript: decorator leaf names recognized as runtime-use
# evidence (NestJS/Angular-style HTTP route-method decorators - the same
# semantic category as the Python Flask/FastAPI route-decorator leaves).
# ---------------------------------------------------------------------------
_TS_JS_ROUTE_DECORATORS = {
    name: f"web-route registration decorator (@{name}) - handler is invoked by the framework's router, not by a statically observed call"
    for name in ("Get", "Post", "Put", "Delete", "Patch", "Options", "Head")
}

_TS_JS_DECORATOR_POLICY: Mapping[str, str] = dict(_TS_JS_ROUTE_DECORATORS)

# ---------------------------------------------------------------------------
# Ruby (PASS-66, PVIZ-065): Rails DSL registration leaves. The metadata is
# only attached to a method whose identity the DSL argument resolves to
# exactly (class-body `before_action :m` through the class/subclass instance
# ancestry, `to: "c#a"` routes to a declared controller's public action),
# so the leaf alone is the whole policy.
# ---------------------------------------------------------------------------
_RUBY_CALLBACK_VERBS = (
    "before_action", "after_action", "around_action",
    "prepend_before_action", "prepend_after_action", "prepend_around_action",
    "append_before_action", "append_after_action", "append_around_action",
    "before_validation", "after_validation",
    "before_save", "after_save", "around_save",
    "before_create", "after_create", "around_create",
    "before_update", "after_update", "around_update",
    "before_destroy", "after_destroy", "around_destroy",
    "after_commit", "after_rollback",
    "after_create_commit", "after_update_commit", "after_destroy_commit", "after_save_commit",
    "after_initialize", "after_find", "after_touch",
)
_RUBY_RAILS_DSL_POLICY: Mapping[str, str] = {
    **{
        verb: f"Rails callback registration ({verb} :name) - invoked by the framework's callback chain, not by a statically observed call"
        for verb in _RUBY_CALLBACK_VERBS
    },
    "validate": "Rails validation registration (validate :name) - invoked by the model's validation run, not by a statically observed call",
    "callback_condition": "Rails callback condition (if:/unless: :name) - invoked by the framework when evaluating the callback, not by a statically observed call",
    "route": "Rails route action (to: \"controller#action\") - invoked by the router/controller dispatch, not by a statically observed call",
    # PVIZ-209 (PASS-76): `resources :x` / `resource :x` conventional actions.
    "resource_route": "Rails resourceful route action (resources/resource conventional action) - invoked by the router/controller dispatch, not by a statically observed call",
}

_TS_JS_ACCESSOR_REASON = (
    "accessor method (get/set) - invoked via property access/assignment, not by a statically observed Call"
)


def cross_language_runtime_hook_reason(
    *,
    language: str,
    metadata_kind: str,
    raw_metadata: Sequence[str],
) -> Optional[str]:
    """Return a RUNTIME_HOOK_EVIDENCE suppression reason for a non-Python
    method candidate, else None.

    `language` must be one of the OwnershipIndex language keys ("java",
    "kotlin", "rust", "typescript_javascript", "ruby"); Go never reaches a
    non-empty metadata_kind (see module docstring) and resolves to None. `raw_metadata` is the method's OWN already-owner-
    qualified metadata (analyzer_store/method_ownership.py::OwnershipIndex.
    metadata_for) - never a file-wide or bare-name list - so recognizing one
    method's annotation/attribute/decorator can never suppress a different,
    unrelated method that merely shares a name or a file.
    """
    if not raw_metadata:
        return None

    if language in ("java", "kotlin") and metadata_kind == "annotation":
        for name in raw_metadata:
            reason = _JAVA_KOTLIN_ANNOTATION_POLICY.get(name)
            if reason:
                return reason
        return None

    if language == "rust" and metadata_kind == "attribute":
        for name in raw_metadata:
            reason = _RUST_ATTRIBUTE_POLICY.get(name)
            if reason:
                return reason
        return None

    if language == "ruby" and metadata_kind == "rails_dsl":
        for name in raw_metadata:
            reason = _RUBY_RAILS_DSL_POLICY.get(name)
            if reason:
                return reason
        return None

    if language == "typescript_javascript":
        if metadata_kind == "decorator":
            for name in raw_metadata:
                reason = _TS_JS_DECORATOR_POLICY.get(name)
                if reason:
                    return reason
            return None
        if metadata_kind == "accessor":
            return _TS_JS_ACCESSOR_REASON

    return None
