// SPDX-License-Identifier: AGPL-3.0-only
//! The data model rustparser_cli serializes: one ParsedFile per source file.

#[allow(unused_imports)]
use serde::{Deserialize, Serialize};
#[allow(unused_imports)]
use crate::producer_flow;
#[allow(unused_imports)]
use std::env;
#[allow(unused_imports)]
use std::fs;
#[allow(unused_imports)]
use std::path::{Path, PathBuf};

#[allow(unused_imports)]
use syn::spanned::Spanned;
#[allow(unused_imports)]
use syn::visit::Visit;
#[allow(unused_imports)]
use syn::{
    Attribute, ExprCall, ExprMethodCall, File, ImplItem, ImplItemFn, ItemConst, ItemEnum,
    ItemExternCrate, ItemFn, ItemImpl, ItemMacro, ItemMod, ItemStatic, ItemStruct, ItemTrait,
    ItemType, ItemUse, ReturnType, TraitItemFn, Type, UseTree, Visibility,
};


#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustUseStatement {
    pub(crate) path: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) alias: Option<String>,
    pub(crate) is_glob: bool,
    pub(crate) is_pub: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>, // e.g. "pub", "pub(crate)"

    // Inline-module path relative to this file's declared module.
    //
    // This is intentionally serialized even when empty. Combined with
    // `lexical_scope_known`, an empty path means a new parser observed this
    // import at file scope; an absent field in older CLI output remains
    // distinguishable downstream as unknown scope.
    #[serde(default)]
    pub(crate) lexical_module_path: Vec<String>,
    #[serde(default)]
    pub(crate) lexical_scope_known: bool,

    // PVIZ-120 (PASS-53): the `use` sits inside a function/method body (at
    // any depth, including an inline `mod` nested in a body). Such an import
    // is visible only inside that block, so it must never take part in
    // module-scope resolution. Serialized only when true.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    // PVIZ-174 (PASS-57): enclosing body label when `in_fn` (see SCOPE fields).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustModDeclaration {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    pub(crate) is_inline: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustFnParam {
    pub(crate) pat: String,
    pub(crate) ty: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustFunction {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    pub(crate) is_async: bool,
    pub(crate) is_unsafe: bool,
    pub(crate) is_const: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) params: Vec<RustFnParam>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) return_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) generics: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) where_clause: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
    pub(crate) is_test: bool,
    // PVIZ-173 (PASS-57): inline-module scope (see RustTrait), so type
    // references can be resolved against the declaring scope's imports.
    pub(crate) lexical_module_path: Vec<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustField {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) name: Option<String>, // unnamed tuple fields have None
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) ty: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustStruct {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) generics: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) fields: Vec<RustField>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) derives: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
    // PVIZ-173 (PASS-57): inline-module scope (see RustTrait), so type
    // references can be resolved against the declaring scope's imports.
    pub(crate) lexical_module_path: Vec<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustEnumVariant {
    pub(crate) name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) kind: Option<String>, // "unit" | "tuple" | "struct"
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) fields: Vec<RustField>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustEnum {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) generics: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) variants: Vec<RustEnumVariant>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) derives: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
    // PVIZ-173 (PASS-57): inline-module scope (see RustTrait), so type
    // references can be resolved against the declaring scope's imports.
    pub(crate) lexical_module_path: Vec<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustTraitMethod {
    pub(crate) name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) sig: Option<String>,
    // PVIZ-222 (PASS-83): the trait declares a default body for it.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) has_default: bool,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustTrait {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    pub(crate) is_unsafe: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) methods: Vec<RustTraitMethod>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) supertraits: Vec<String>,
    // PVIZ-062 (PASS-35): inline-module scope (`mod a { trait T {} }` ->
    // ["a"]) relative to the file's module_path, so trait identity can be
    // keyed by its real module rather than by a file-wide simple name.
    pub(crate) lexical_module_path: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustImplMethod {
    pub(crate) name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) sig: Option<String>,
    pub(crate) is_pub: bool,
    // PVIZ-050 (PASS-17): the method's own attribute leaf names (e.g.
    // "no_mangle", "get"), captured the same way free-standing function
    // attrs already are via extract_all_attributes(). Previously absent
    // from this struct, so impl/trait methods carried zero attribute
    // evidence end to end despite the free function path already having it.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    // PVIZ-188 (PASS-73): the method signature's parameters (receiver
    // included as `self`), return type and own generics, extracted exactly
    // like a free function's (`sig_params_and_return`), so impl-method
    // signatures feed the same scoped `rust:type_ref` resolver.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) params: Vec<RustFnParam>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) return_type: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) generics: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustImpl {
    pub(crate) target: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) trait_name: Option<String>,
    pub(crate) methods: Vec<RustImplMethod>,
    pub(crate) is_unsafe: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) generics: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) where_clause: Option<String>,
    // PVIZ-062 (PASS-35): inline-module scope of the impl block, used to
    // resolve `trait_name` against the use statements of the same scope.
    pub(crate) lexical_module_path: Vec<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
    // 2026-12-09 (overhaul phase 1): the impl's associated types, `type Target = T;` -> ("Target", "T")
    // (Deref targets, Iterator items, Output types: what the std signature pack and typed chains read).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) assoc_types: Vec<(String, String)>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustTypeAlias {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    pub(crate) target: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) generics: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attrs: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustStringConst {
    pub(crate) name: String,
    // the inline `mod a { mod b { .. } }` path inside the file ("a::b"); empty at the file's top level
    #[serde(skip_serializing_if = "String::is_empty")]
    pub(crate) module: String,
    pub(crate) value: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustConst {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) ty: Option<String>,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustStatic {
    pub(crate) name: String,
    pub(crate) is_pub: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) vis: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) ty: Option<String>,
    pub(crate) is_mut: bool,
    // PVIZ-174 (PASS-57): the item sits inside a function/method body or a
    // const/static initializer block (`in_fn`, serialized only when true);
    // `fn_scope` names that enclosing body ("outer", "Store::save",
    // "{const X}", nested bodies joined by "/": "outer/inner"). Such an item is not a
    // module-scope item: it is only nameable inside that block.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) in_fn: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) fn_scope: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustExternCrate {
    pub(crate) name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) rename: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustMacroCall {
    pub(crate) path: String,
}

/// Function-body call-site evidence (PVIZ-005 PASS-7 / PVIZ-034).
///
/// `caller_name` + `caller_owner` identify the enclosing function/method —
/// this is the piece that was structurally absent before PASS-7 (item-level
/// visitors captured declarations only, never walked into function bodies).
#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustCallSite {
    pub(crate) kind: String, // "call" | "method_call"
    pub(crate) caller_name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) caller_owner: Option<String>, // impl target type or trait name, if any
    // PVIZ-184 (PASS-73): the caller is itself a block-local fn; this names
    // the enclosing body it is declared in (its `fn_scope`: "outer",
    // "Store::save", "outer/inner"). Absent for module-scope callers.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) caller_scope: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) callee_path: Option<String>, // ExprCall with a Path callee, e.g. "foo::bar", "Self::new"
    // Accuracy overhaul (DYNAMIC calls, 2026-12-11): an ExprCall whose callee is not a path but a VALUE -- a field
    // (`(self.f)(x)`: "field"), an element (`handlers[i](x)`: "container") or a call's result (`make()(x)`,
    // `self.get()(x)`: "call_result"), through parentheses. Absent for a path callee or a closure literal.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) callee_value: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) method_name: Option<String>, // ExprMethodCall method name
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) receiver: Option<String>, // stringified receiver expression (method calls only)
    pub(crate) line: u32,
    // PVIZ-242 (PASS-93): inline-module scope of the call site (the
    // `module_stack`), always emitted by this binary -- absent means an older
    // binary (scope unknown). Paths written in the body (UFCS `Trait::m`,
    // `Type::m`) resolve from this scope plus the caller's body.
    #[serde(default)]
    pub(crate) lexical_module_path: Vec<String>,
    // PVIZ-242 (PASS-93): the receiver is a plain parameter of the enclosing
    // fn, never re-bound by any pattern (let / match / closure params / ...)
    // or a possibly-binding statement macro in its body, whose type is
    // `dyn A + B` / `impl A + B` / a type parameter `T: A + B` (fn, impl or
    // trait generics plus `where` clauses), possibly behind references: the
    // written trait bound paths. Empty otherwise.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) receiver_bounds: Vec<String>,
    // CR02 (D-RS1): the receiver is a single identifier naming a parameter
    // of the enclosing fn under the SAME conditions as receiver_bounds (never
    // re-bound by any pattern or a possibly-binding statement macro in the
    // body) whose written type is a concrete path type, possibly behind
    // references (`&Foo`, `&mut a::Foo<T>`, `Self`): that path, spaces
    // removed. Never a type parameter, `dyn` / `impl` trait, tuple, slice,
    // array, pointer or fn type.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) receiver_param_type: Option<String>,
    // PVIZ-242 (PASS-93): the caller is a trait's default method body
    // (`caller_owner` is then the trait name).
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) caller_trait_default: bool,
    // PVIZ-242 (PASS-93): a qualified-self callee `<Ty as Trait>::m(..)` /
    // `<Ty>::m(..)`: the self type and (when written) the trait path.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) qself_type: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) qself_trait: Option<String>,
    // PVIZ-242 (PASS-93): the qualified self type / the head of a two-segment
    // callee path (`T::m`) names a type parameter in scope (fn, impl or trait
    // generics); `qualifier_bounds` are that parameter's trait bounds.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) generic_qualifier: bool,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) qualifier_bounds: Vec<String>,
    // FW-08/FW-09/FW-11 (campaign PVIZ-FRAMEWORK-20261020, pass F02):
    // registration evidence, facts only (never changes call classification).
    // `pos`: [line, col] of the callee name token (the last path segment of
    // a path callee, the method name of a method call) -- `line` above is
    // the start of the whole expression (a chain's head); `pos` names the
    // call within its file and is what `recv_call` / `recv_binding` / arg
    // line+col refer to. `args`: the first MAX_CALL_ARGS arguments (see
    // RustArg), `args_total` when there are more. `recv_call`: the receiver
    // is itself a call (`Router::new().route(..)`), linked by its line/col.
    // `recv_binding`: the receiver is a plain identifier whose visible `let`
    // binding (innermost scope, source order -- a later `let x = ..`
    // shadows) is initialized by exactly the call at that [line, col].
    #[serde(default)]
    pub(crate) pos: [u32; 2],
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) args: Vec<RustArg>,
    #[serde(default, skip_serializing_if = "is_zero_usize")]
    pub(crate) args_total: usize,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) recv_call: Option<Box<RustArg>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) recv_binding: Option<[u32; 2]>,
}

pub(crate) fn is_zero_usize(v: &usize) -> bool {
    *v == 0
}

pub(crate) const MAX_CALL_ARGS: usize = 6;
pub(crate) const MAX_ARG_TEXT: usize = 256;
pub(crate) const MAX_ARG_DEPTH: u32 = 3;
// 2026-12-02: the receiver of a method call inside an argument (`get(a).post(b).delete(c)`) is the same
// argument continued, not a nested one: it keeps its depth for up to MAX_RECV_CHAIN steps. With the receiver
// counted as one more level, the head of a three-method axum router lost its handler and the whole route its
// methods.
pub(crate) const MAX_RECV_CHAIN: u32 = 12;

/// FW-08/FW-09 (pass F02): one bounded call-argument fact. kind:
///   str | int | float | bool | char   a literal; `value` (strings unescaped,
///                                     <= MAX_ARG_TEXT bytes, `truncated`)
///   path        a path expression (`handler`, `handlers::list`,
///               `Self::m`); `value` = the path text (RustCallSite.
///               callee_path spelling); `binding` for a local `let`
///   closure     a closure; `closure` = its 1-based ordinal among the
///               closures of the enclosing fn body (source order)
///   call        `f(..)`; `value` = the callee path, `args` (nested)
///   method_call `r.m(..)`; `name` = method, `args` (nested), `recv` = the
///               receiver's own summary (`get(h).post(h2)`,
///               `web::get().to(h)`), nested up to MAX_ARG_DEPTH
///   macro       `m!(..)`; `value` = the macro path
///   ref         `&x` / `&mut x`: the operand's summary in `recv`
///   other       anything else; `value` = its token text (bounded)
/// `line`/`col` locate a call / method_call argument (its callee token).
#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustArg {
    #[serde(default)]
    pub(crate) index: usize,
    pub(crate) kind: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) value: Option<String>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub(crate) truncated: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) closure: Option<u32>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub(crate) args: Vec<RustArg>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) recv: Option<Box<RustArg>>,
    #[serde(default, skip_serializing_if = "is_zero_u32")]
    pub(crate) line: u32,
    #[serde(default, skip_serializing_if = "is_zero_u32")]
    pub(crate) col: u32,
    // a single-identifier path argument's visible `let` binding initialized
    // by the call at [line, col] (RustCallSite.recv_binding rule)
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) binding: Option<[u32; 2]>,
}

pub(crate) fn is_zero_u32(v: &u32) -> bool {
    *v == 0
}

/// FW-11 (pass F02): lexical `let` bindings of one fn body (innermost scope
/// last) -> the [line, col] of the call initializing them (None: bound to
/// anything else, a parameter, a closure parameter, a pattern part).
#[derive(Default)]
pub(crate) struct LetFrame {
    pub(crate) scopes: Vec<std::collections::HashMap<String, Option<[u32; 2]>>>,
    pub(crate) closures: std::collections::HashMap<(u32, u32), u32>,
    pub(crate) next_closure: u32,
}

/// PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
/// `type_simple` is the bare simple name of the constructed type (`Self`
/// inside an impl is already resolved to the impl's own target type name
/// here, since that resolution is syntactic, not semantic). Resolution to
/// a concrete (file, class) happens in Python (rust_call_graph.py), reusing
/// the same same-file/`use`-alias/module-path identity index already built
/// for call resolution.
/// PVIZ-207 (PASS-75): `evidence_kind` "producer_chain" hints carry an empty
/// `type_simple` and their `value_sites` (struct-literal types and callee
/// paths, in `RustCallSite.callee_path` spelling) instead; Python proves or
/// drops them. `caller_scope` is the enclosing body label of a block-local
/// fn (the same spelling as `RustCallSite.caller_scope`); `trait_default`
/// marks a trait's default method (`caller_owner` is then the trait).
#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustProducerHint {
    pub(crate) func_name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) caller_owner: Option<String>,
    pub(crate) type_simple: String,
    pub(crate) evidence_kind: String, // direct_return | local_constructed_return | branch_agreement | producer_chain
    #[serde(skip_serializing_if = "Vec::is_empty", default)]
    pub(crate) value_sites: Vec<RustProducerValueSite>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub(crate) caller_scope: Option<String>,
    #[serde(skip_serializing_if = "std::ops::Not::not", default)]
    pub(crate) trait_default: bool,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustProducerValueSite {
    pub(crate) kind: String, // new | call
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub(crate) type_simple: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none", default)]
    pub(crate) callee_path: Option<String>,
}

impl RustProducerHint {
    /// PVIZ-207 (PASS-75): one hint from a `producer_flow` result.
    pub(crate) fn from_flow(
        flow: producer_flow::ProducerFlow,
        func_name: String,
        caller_owner: Option<String>,
        caller_scope: Option<String>,
        trait_default: bool,
    ) -> Self {
        let (type_simple, evidence_kind, value_sites) = match flow {
            producer_flow::ProducerFlow::Direct(ty, kind) => (ty, kind.to_string(), Vec::new()),
            producer_flow::ProducerFlow::Chain(sites) => (
                String::new(),
                "producer_chain".to_string(),
                sites
                    .into_iter()
                    .map(|site| match site {
                        producer_flow::ValueSite::Ty(t) => {
                            RustProducerValueSite { kind: "new".to_string(), type_simple: Some(t), callee_path: None }
                        }
                        producer_flow::ValueSite::Call(p) => {
                            RustProducerValueSite { kind: "call".to_string(), type_simple: None, callee_path: Some(p) }
                        }
                    })
                    .collect(),
            ),
        };
        RustProducerHint { func_name, caller_owner, type_simple, evidence_kind, value_sites, caller_scope, trait_default }
    }
}

/// PVIZ-071 (PASS-21): one entry per `local.method(...)` call site whose
/// receiver, at that point in the enclosing function/method body, is
/// unambiguously bound (direct assignment, simple alias, or agreeing
/// if/else branches -- never a parameter/field/container) to the result of
/// exactly one top-level `path(...)` call expression. `producer_callee_path`
/// is the EXACT same string shape `RustCallSite.callee_path` already uses
/// (`"make_store"`, `"Self::new"`, `"Store::new"`, `"module::make_store"`),
/// so Python can resolve it through the identical same-file/`Self`-impl/
/// `use`-alias/module-path cascade `rust_call_graph.py` already builds for
/// ordinary `kind == "call"` resolution -- never a second identity scheme.
/// Whether that resolved function is actually a PROVEN producer (checked
/// against the canonical `producer_hints` evidence) is decided entirely in
/// Python.
#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct RustReceiverBindRef {
    pub(crate) caller_name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) caller_owner: Option<String>,
    pub(crate) line: u32,
    pub(crate) receiver_name: String,
    pub(crate) method: String,
    pub(crate) producer_callee_path: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub(crate) struct ParsedFile {
    pub(crate) ok: bool,
    pub(crate) parse_status: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) error: Option<String>,
    pub(crate) problems: Vec<String>,

    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) module_path: Option<String>,

    // Dependencies / structure
    pub(crate) use_statements: Vec<RustUseStatement>,
    pub(crate) mod_declarations: Vec<RustModDeclaration>,

    // Symbols
    pub(crate) functions: Vec<RustFunction>,
    pub(crate) structs: Vec<RustStruct>,
    pub(crate) enums: Vec<RustEnum>,
    pub(crate) traits: Vec<RustTrait>,
    pub(crate) impls: Vec<RustImpl>,
    pub(crate) type_aliases: Vec<RustTypeAlias>,

    // Extra “no-compiler” richness
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) consts: Vec<RustConst>,
    // Phase 7 (2026-12-02): module-scope `const` / non-`mut` `static` items whose value is a string literal,
    // with the inline module path they sit in, for URLs built from constants.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) string_consts: Vec<RustStringConst>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) statics: Vec<RustStatic>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) extern_crates: Vec<RustExternCrate>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) macro_calls: Vec<RustMacroCall>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) calls: Vec<RustCallSite>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) producer_hints: Vec<RustProducerHint>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) receiver_binds: Vec<RustReceiverBindRef>,

    // Metadata
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) attributes: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) doc: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub(crate) cfg: Vec<String>,
    pub(crate) has_macro_use: bool,
    pub(crate) is_lib: bool,
    pub(crate) is_main: bool,
    pub(crate) is_mod: bool,
    pub(crate) loc_code: i32,
}
