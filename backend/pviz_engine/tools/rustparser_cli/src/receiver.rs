// SPDX-License-Identifier: AGPL-3.0-only
//! Receiver facts and receiver-binding collection (PVIZ-242 / FW-11): which type a method call's
//! receiver is bound to, from parameters, bounds and local lets.

#[allow(unused_imports)]
use serde::{Deserialize, Serialize};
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

#[allow(unused_imports)]
use crate::model::*;
#[allow(unused_imports)]
use crate::producer_flow;
#[allow(unused_imports)]
use crate::spans;
#[allow(unused_imports)]
use crate::spans::rust_callee_path_of;

/// PVIZ-242 (PASS-93): per-fn receiver facts (see RustCallSite.receiver_bounds).
#[derive(Default)]
pub(crate) struct RecvCtx {
    pub(crate) bounds: std::collections::HashMap<String, Vec<String>>,
    // CR02 (D-RS1): parameter -> concrete written path type (see
    // RustCallSite.receiver_param_type)
    pub(crate) param_types: std::collections::HashMap<String, String>,
    pub(crate) trait_default: bool,
    // every type parameter in scope -> its trait bounds
    pub(crate) generic_bounds: std::collections::HashMap<String, Vec<String>>,
}

/// Every identifier any pattern in a body binds (let, match arms, `for`,
/// `if let`, closure params, nested fn params -- over-collection only makes
/// a receiver unknown).
pub(crate) struct PatNames {
    pub(crate) names: std::collections::HashSet<String>,
}

impl<'ast> Visit<'ast> for PatNames {
    fn visit_pat_ident(&mut self, node: &'ast syn::PatIdent) {
        self.names.insert(node.ident.to_string());
        syn::visit::visit_pat_ident(self, node);
    }
}

/// std macros that never introduce a binding visible after them.
pub(crate) const NON_BINDING_MACROS: &[&str] = &[
    "println", "print", "eprintln", "eprint", "format", "write", "writeln", "assert", "assert_eq",
    "assert_ne", "debug_assert", "debug_assert_eq", "debug_assert_ne", "panic", "todo", "unimplemented",
    "unreachable", "dbg", "vec", "format_args",
];

/// A statement-position macro (other than NON_BINDING_MACROS) whose tokens
/// mention `name` may expand to a `let name = ..` that shadows it.
pub(crate) struct MacroBinder<'n> {
    pub(crate) name: &'n str,
    pub(crate) found: bool,
}

impl<'n> MacroBinder<'n> {
    fn check(&mut self, mac: &syn::Macro) {
        let leaf = mac.path.segments.last().map(|s| s.ident.to_string()).unwrap_or_default();
        if !NON_BINDING_MACROS.contains(&leaf.as_str()) && producer_flow::tokens_mention(&mac.tokens, self.name) {
            self.found = true;
        }
    }
}

impl<'ast, 'n> Visit<'ast> for MacroBinder<'n> {
    fn visit_stmt(&mut self, node: &'ast syn::Stmt) {
        match node {
            syn::Stmt::Macro(m) => self.check(&m.mac),
            syn::Stmt::Expr(syn::Expr::Macro(m), Some(_)) => self.check(&m.mac),
            _ => {}
        }
        syn::visit::visit_stmt(self, node);
    }
}

pub(crate) fn trait_bound_paths<'a>(bounds: impl Iterator<Item = &'a syn::TypeParamBound>) -> Vec<String> {
    let mut out = Vec::new();
    for b in bounds {
        if let syn::TypeParamBound::Trait(tb) = b {
            if matches!(tb.modifier, syn::TraitBoundModifier::Maybe(_)) {
                continue;
            }
            let p = &tb.path;
            out.push(quote::quote!(#p).to_string());
        }
    }
    out
}

/// Bounds of type parameter `name` in `generics` (inline + `where`), None
/// when `generics` declares no such type parameter.
pub(crate) fn type_param_bounds(name: &str, generics: &syn::Generics) -> Option<Vec<String>> {
    let mut found = false;
    let mut out = Vec::new();
    for gp in generics.params.iter() {
        if let syn::GenericParam::Type(tp) = gp {
            if tp.ident == name {
                found = true;
                out.extend(trait_bound_paths(tp.bounds.iter()));
            }
        }
    }
    if !found {
        return None;
    }
    if let Some(wc) = &generics.where_clause {
        for pred in wc.predicates.iter() {
            if let syn::WherePredicate::Type(pt) = pred {
                if let syn::Type::Path(tp) = &pt.bounded_ty {
                    if tp.qself.is_none() && tp.path.is_ident(name) {
                        out.extend(trait_bound_paths(pt.bounds.iter()));
                    }
                }
            }
        }
    }
    Some(out)
}

pub(crate) fn receiver_type_bounds(ty: &syn::Type, generics: &[&syn::Generics]) -> Vec<String> {
    match ty {
        syn::Type::Reference(r) => receiver_type_bounds(&r.elem, generics),
        syn::Type::Paren(p) => receiver_type_bounds(&p.elem, generics),
        syn::Type::Group(g) => receiver_type_bounds(&g.elem, generics),
        syn::Type::TraitObject(t) => trait_bound_paths(t.bounds.iter()),
        syn::Type::ImplTrait(t) => trait_bound_paths(t.bounds.iter()),
        syn::Type::Path(p)
            if p.qself.is_none()
                && p.path.leading_colon.is_none()
                && p.path.segments.len() == 1
                && matches!(p.path.segments[0].arguments, syn::PathArguments::None) =>
        {
            let name = p.path.segments[0].ident.to_string();
            for g in generics {
                if let Some(b) = type_param_bounds(&name, g) {
                    return b;
                }
            }
            Vec::new()
        }
        _ => Vec::new(),
    }
}

/// CR02 (D-RS1): a concrete written path type behind any references /
/// parentheses, spaces removed; None for type parameters (first segment),
/// qualified-self paths and every non-path type.
pub(crate) fn concrete_path_type(ty: &syn::Type, type_params: &std::collections::HashSet<String>) -> Option<String> {
    match ty {
        syn::Type::Reference(r) => concrete_path_type(&r.elem, type_params),
        syn::Type::Paren(p) => concrete_path_type(&p.elem, type_params),
        syn::Type::Group(g) => concrete_path_type(&g.elem, type_params),
        syn::Type::Path(tp) if tp.qself.is_none() => {
            let first = tp.path.segments.first()?.ident.to_string();
            if type_params.contains(&first) {
                return None;
            }
            Some(quote::quote!(#tp).to_string().replace(' ', ""))
        }
        // `buf: &[u8]` / `&mut [T]` / `[u8; 4]`: a slice or array -- std's methods whatever the element type
        syn::Type::Slice(_) | syn::Type::Array(_) => Some(quote::quote!(#ty).to_string().replace(' ', "")),
        _ => None,
    }
}

/// PVIZ-242 (PASS-93): receiver facts of one fn body. `outer` is the
/// enclosing impl/trait's generics for methods (a nested item fn cannot use
/// them).
pub(crate) fn recv_ctx(sig: &syn::Signature, block: &syn::Block, outer: Option<&syn::Generics>, trait_default: bool) -> RecvCtx {
    let mut pats = PatNames { names: std::collections::HashSet::new() };
    pats.visit_block(block);
    let mut gens: Vec<&syn::Generics> = vec![&sig.generics];
    if let Some(g) = outer {
        gens.push(g);
    }
    let mut generic_bounds = std::collections::HashMap::new();
    for g in gens.iter().rev() {
        for gp in g.params.iter() {
            if let syn::GenericParam::Type(tp) = gp {
                let n = tp.ident.to_string();
                if let Some(b) = type_param_bounds(&n, g) {
                    generic_bounds.insert(n, b);
                }
            }
        }
    }
    let mut bounds = std::collections::HashMap::new();
    let mut param_types = std::collections::HashMap::new();
    let type_params: std::collections::HashSet<String> = gens
        .iter()
        .flat_map(|g| g.params.iter())
        .filter_map(|gp| match gp {
            syn::GenericParam::Type(tp) => Some(tp.ident.to_string()),
            _ => None,
        })
        .collect();
    for arg in sig.inputs.iter() {
        let syn::FnArg::Typed(pt) = arg else {
            continue;
        };
        let syn::Pat::Ident(pi) = &*pt.pat else {
            continue;
        };
        if pi.subpat.is_some() || pi.by_ref.is_some() {
            continue;
        }
        let name = pi.ident.to_string();
        if pats.names.contains(&name) {
            continue;
        }
        let mut mb = MacroBinder { name: &name, found: false };
        mb.visit_block(block);
        if mb.found {
            continue;
        }
        let b = receiver_type_bounds(&pt.ty, &gens);
        if !b.is_empty() {
            bounds.insert(name, b);
        } else if let Some(t) = concrete_path_type(&pt.ty, &type_params) {
            param_types.insert(name, t);
        }
    }
    RecvCtx { bounds, param_types, trait_default, generic_bounds }
}

/// Collector used by `rust_collect_receiver_binds`'s throwaway-scope scan
/// (loops/match/etc.): finds every top-level `local.method(...)` call site
/// against a SNAPSHOT env, without crossing a closure boundary (no capture)
/// and without propagating any new bindings back to the caller.
pub(crate) struct ReceiverCallCollector<'a> {
    pub(crate) env: &'a std::collections::HashMap<String, String>,
    pub(crate) caller_name: String,
    pub(crate) caller_owner: Option<String>,
    pub(crate) out: Vec<RustReceiverBindRef>,
}

impl<'a, 'ast> Visit<'ast> for ReceiverCallCollector<'a> {
    fn visit_expr_method_call(&mut self, node: &'ast ExprMethodCall) {
        emit_receiver_bind_if_matches(node, self.env, &self.caller_name, self.caller_owner.as_deref(), &mut self.out);
        syn::visit::visit_expr_method_call(self, node);
    }

    fn visit_expr_closure(&mut self, _node: &'ast syn::ExprClosure) {
        // Never descend into a closure's independent, possibly-deferred
        // control flow -- no capture.
    }
}

pub(crate) fn emit_receiver_bind_if_matches(
    node: &ExprMethodCall,
    env: &std::collections::HashMap<String, String>,
    caller_name: &str,
    caller_owner: Option<&str>,
    out: &mut Vec<RustReceiverBindRef>,
) {
    let recv_name = match &*node.receiver {
        syn::Expr::Path(p) if p.path.segments.len() == 1 => p.path.segments[0].ident.to_string(),
        _ => return,
    };
    let producer_callee_path = match env.get(&recv_name) {
        Some(v) => v.clone(),
        None => return,
    };
    out.push(RustReceiverBindRef {
        caller_name: caller_name.to_string(),
        caller_owner: caller_owner.map(|s| s.to_string()),
        line: spans::line_of(node),
        receiver_name: recv_name,
        method: node.method.to_string(),
        producer_callee_path,
    });
}

/// Emits a bind ref if `expr` is itself a direct top-level
/// `recv.method(...)` call whose `recv` is currently bound in `env` --
/// bounded exactly like the Go/Java/Kotlin equivalents: only the
/// expression's OWN top level is checked, never a recursive descent into
/// nested argument sub-expressions.
pub(crate) fn emit_if_expr_matches(
    expr: &syn::Expr,
    env: &std::collections::HashMap<String, String>,
    caller_name: &str,
    caller_owner: Option<&str>,
    out: &mut Vec<RustReceiverBindRef>,
) {
    if let syn::Expr::MethodCall(mc) = expr {
        emit_receiver_bind_if_matches(mc, env, caller_name, caller_owner, out);
    }
    // Fork patch 0112 (CALLGRAPH-02): also the calls on a bound local NESTED in the expression (`wfile(td.path()..)`,
    // `x.a().b()`, `Some(x.len())`), never across a closure. A name any pattern inside the expression binds (match arm,
    // `if let`, closure parameter) may shadow the local there, so those names are left out of the scan.
    let mut shadow = PatNames { names: std::collections::HashSet::new() };
    shadow.visit_expr(expr);
    let scoped: std::collections::HashMap<String, String> = env
        .iter()
        .filter(|(k, _)| !shadow.names.contains(*k))
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    if scoped.is_empty() {
        return;
    }
    let mut collector = ReceiverCallCollector {
        env: &scoped,
        caller_name: caller_name.to_string(),
        caller_owner: caller_owner.map(|s| s.to_string()),
        out: Vec::new(),
    };
    collector.visit_expr(expr);
    for b in collector.out {
        if !out.iter().any(|o| o.line == b.line && o.receiver_name == b.receiver_name && o.method == b.method) {
            out.push(b);
        }
    }
}

/// Fork patch 0112 (CALLGRAPH-02): the callee path `rust_callee_path_of` reads from `f(..)` / `T::f(..)`, also when the
/// call is unwrapped once by `?`, `.unwrap()` or `.expect(..)`. An unwrapped path carries a trailing `?`: the value is
/// the first generic argument of the callee's declared `Result<T, _>` / `Option<T>` return type.
pub(crate) fn rust_bound_callee_path_of(expr: &syn::Expr) -> Option<String> {
    // `Arc::new(Notify::new())` / `Rc::new(..)` / `Box::new(..)`: the pointer derefs to the inner value; its methods
    // are the inner type's (but the pointer's own trait methods -- `*` marks the indirection)
    if let syn::Expr::Call(call) = expr {
        if let syn::Expr::Path(p) = &*call.func {
            let segs: Vec<String> = p.path.segments.iter().map(|s| s.ident.to_string()).collect();
            let n = segs.len();
            if call.args.len() == 1 && n >= 2 && segs[n - 1] == "new"
                && matches!(segs[n - 2].as_str(), "Arc" | "Rc" | "Box")
            {
                return rust_bound_callee_path_of(&call.args[0]).map(|inner| format!("{}*", inner));
            }
        }
    }
    if let Some(p) = rust_callee_path_of(expr) {
        return Some(p);
    }
    match expr {
        syn::Expr::Try(t) => rust_callee_path_of(&t.expr).map(|p| format!("{}?", p)),
        syn::Expr::MethodCall(mc)
            if (mc.method == "unwrap" && mc.args.is_empty()) || (mc.method == "expect" && mc.args.len() == 1) =>
        {
            rust_callee_path_of(&mc.receiver).map(|p| format!("{}?", p))
        }
        _ => None,
    }
}

/// Fork patch 0147: the local `expr` is another name for -- `x`, `&x`, `&mut x`, `(x)`, `x.clone()`.
pub(crate) fn alias_source(expr: &syn::Expr) -> Option<String> {
    match expr {
        syn::Expr::Path(p) if p.qself.is_none() && p.path.segments.len() == 1 => {
            Some(p.path.segments[0].ident.to_string())
        }
        syn::Expr::Reference(r) => alias_source(&r.expr),
        syn::Expr::Paren(p) => alias_source(&p.expr),
        syn::Expr::MethodCall(mc) if mc.method == "clone" && mc.args.is_empty() => alias_source(&mc.receiver),
        _ => None,
    }
}

/// `Suffix(ref s)` / `Error::Io(err)` / `Kind::Named { inner, path: p }` (a match arm, `if let`, `while let`): each
/// plain name the variant pattern binds, with `%<variant path>#<index>` (tuple variant) or `%<variant path>.<field>`
/// (struct variant) -- the value is that payload of the variant, typed by the enum's declaration. Or-patterns,
/// nested patterns and anything else bind nothing here.
pub(crate) fn variant_pattern_binds(pat: &syn::Pat) -> Vec<(String, String)> {
    let mut out = Vec::new();
    let plain = |p: &syn::Pat| -> Option<String> {
        match p {
            syn::Pat::Ident(pi) if pi.subpat.is_none() => Some(pi.ident.to_string()),
            _ => None,
        }
    };
    match pat {
        syn::Pat::TupleStruct(ts) if ts.qself.is_none() => {
            let p = &ts.path;
            let path = quote::quote!(#p).to_string().replace(' ', "");
            for (i, elem) in ts.elems.iter().enumerate() {
                if let Some(n) = plain(elem) {
                    out.push((n, format!("%{}#{}", path, i)));
                }
            }
        }
        syn::Pat::Struct(st) if st.qself.is_none() => {
            let p = &st.path;
            let path = quote::quote!(#p).to_string().replace(' ', "");
            for f in st.fields.iter() {
                if let (syn::Member::Named(key), Some(n)) = (&f.member, plain(&f.pat)) {
                    out.push((n, format!("%{}.{}", path, key)));
                }
            }
        }
        syn::Pat::Reference(r) => return variant_pattern_binds(&r.pat),
        _ => {}
    }
    out
}

/// `env_without_pat`, then the names a variant pattern binds to its payload (`variant_pattern_binds`).
pub(crate) fn env_for_pat(
    env: &std::collections::HashMap<String, String>,
    pat: &syn::Pat,
    scrutinee: Option<&syn::Expr>,
) -> std::collections::HashMap<String, String> {
    let mut inner = env_without_pat(env, pat);
    for (n, v) in variant_pattern_binds(pat) {
        inner.insert(n, v);
    }
    // `if let Some(h) = self.slot.take()` / `match rx.recv().await { Some(msg) => .. }` / `while let Ok(n) = f(..)`:
    // the name holds the unwrapped value of the scrutinee CALL -- `^<line>:<col>`, that call's position (the call
    // graph continues on the first argument of its declared `Option<T>` / `Result<T, _>`)
    if let (syn::Pat::TupleStruct(ts), Some(scr)) = (pat, scrutinee) {
        let last = ts.path.segments.last().map(|s| s.ident.to_string()).unwrap_or_default();
        if ts.qself.is_none() && ts.elems.len() == 1 && (last == "Some" || last == "Ok") {
            if let syn::Pat::Ident(pi) = &ts.elems[0] {
                let mut e = crate::visitor::FileVisitor::strip(scr);
                while let syn::Expr::Reference(r) = e {
                    e = crate::visitor::FileVisitor::strip(&r.expr);
                }
                if pi.subpat.is_none() {
                    if let Some([line, col]) = crate::visitor::FileVisitor::call_key(e) {
                        if line > 0 {
                            inner.insert(pi.ident.to_string(), format!("^{}:{}", line, col));
                        }
                    }
                }
            }
        }
    }
    inner
}

/// The env key of a parameter's written type (a key no identifier can be, so no receiver bind matches it).
fn param_type_key(name: &str) -> String {
    format!("\u{1}{}", name)
}

/// Seeds `env` with the written types of the fn's plain-named parameters (`xs: &[Entry]` -> key "\u{1}xs"), read
/// only to type a `for` loop's element.
pub(crate) fn seed_param_types(sig: &syn::Signature, env: &mut std::collections::HashMap<String, String>) {
    for input in sig.inputs.iter() {
        if let syn::FnArg::Typed(pt) = input {
            if let syn::Pat::Ident(pi) = &*pt.pat {
                let ty = &pt.ty;
                env.insert(param_type_key(&pi.ident.to_string()), quote::quote!(#ty).to_string());
            }
        }
    }
}

/// The element types iterating a value of type `ty` yields, through `adapter` (`""` for `for x in xs`, or the
/// `iter` / `iter_mut` / `into_iter` / `values` / `values_mut` / `into_values` / `keys` / `into_keys` method):
/// `Vec<T>` / `&[T]` / `[T; N]` / `VecDeque<T>` / `HashSet<T>` / .. -> [T]; a map -> [K, V] (an entry), [V] for
/// `values`, [K] for `keys`. Empty for anything else.
fn element_types(ty: &syn::Type, adapter: &str) -> Vec<syn::Type> {
    match ty {
        syn::Type::Reference(r) => element_types(&r.elem, adapter),
        syn::Type::Paren(p) => element_types(&p.elem, adapter),
        syn::Type::Group(g) => element_types(&g.elem, adapter),
        syn::Type::Slice(s) if matches!(adapter, "" | "iter" | "iter_mut" | "into_iter") => vec![(*s.elem).clone()],
        syn::Type::Array(a) if matches!(adapter, "" | "iter" | "iter_mut" | "into_iter") => vec![(*a.elem).clone()],
        syn::Type::Path(tp) if tp.qself.is_none() => {
            let Some(seg) = tp.path.segments.last() else { return Vec::new() };
            let args: Vec<syn::Type> = match &seg.arguments {
                syn::PathArguments::AngleBracketed(a) => a
                    .args
                    .iter()
                    .filter_map(|g| if let syn::GenericArgument::Type(t) = g { Some(t.clone()) } else { None })
                    .collect(),
                _ => Vec::new(),
            };
            let name = seg.ident.to_string();
            let seq = matches!(name.as_str(), "Vec" | "VecDeque" | "HashSet" | "BTreeSet" | "BinaryHeap" | "LinkedList");
            let map = matches!(name.as_str(), "HashMap" | "BTreeMap" | "IndexMap");
            if seq && args.len() == 1 && matches!(adapter, "" | "iter" | "iter_mut" | "into_iter") {
                return args;
            }
            if map && args.len() >= 2 {
                return match adapter {
                    "" | "iter" | "iter_mut" | "into_iter" => vec![args[0].clone(), args[1].clone()],
                    "values" | "values_mut" | "into_values" => vec![args[1].clone()],
                    "keys" | "into_keys" => vec![args[0].clone()],
                    _ => Vec::new(),
                };
            }
            Vec::new()
        }
        _ => Vec::new(),
    }
}

/// `for x in xs` / `for x in &xs` / `for x in xs.iter()` / `for (k, v) in map` / `for v in map.values()`: the names
/// the loop pattern binds to the iterated collection's element type(s), as `@<type>` -- the collection a local with a
/// written type (`let xs: Vec<Entry> = ..`) or a parameter (`xs: &[Entry]`). Nothing when the element is not a
/// path type or the collection's type is not known.
fn for_loop_binds(
    pat: &syn::Pat,
    iterated: &syn::Expr,
    env: &std::collections::HashMap<String, String>,
) -> Vec<(String, String)> {
    let mut e = crate::visitor::FileVisitor::strip(iterated);
    while let syn::Expr::Reference(r) = e {
        e = crate::visitor::FileVisitor::strip(&r.expr);
    }
    let mut adapter = String::new();
    if let syn::Expr::MethodCall(mc) = e {
        let m = mc.method.to_string();
        if mc.args.is_empty() && matches!(m.as_str(), "iter" | "iter_mut" | "into_iter" | "values" | "values_mut"
            | "into_values" | "keys" | "into_keys")
        {
            adapter = m;
            e = crate::visitor::FileVisitor::strip(&mc.receiver);
        }
    }
    let name = match e {
        syn::Expr::Path(p) if p.qself.is_none() && p.path.segments.len() == 1 => p.path.segments[0].ident.to_string(),
        _ => return Vec::new(),
    };
    let text = match env.get(&name) {
        Some(v) if v.starts_with('@') => v[1..].to_string(),
        Some(_) => return Vec::new(),
        None => match env.get(&param_type_key(&name)) {
            Some(t) => t.clone(),
            None => return Vec::new(),
        },
    };
    let Ok(ty) = syn::parse_str::<syn::Type>(&text) else { return Vec::new() };
    let elems = element_types(&ty, &adapter);
    let as_bind = |t: &syn::Type| -> Option<String> {
        let mut t = t;
        while let syn::Type::Reference(r) = t {
            t = &r.elem;
        }
        match t {
            syn::Type::Path(tp) if tp.qself.is_none() => Some(format!("@{}", quote::quote!(#tp).to_string().replace(' ', ""))),
            _ => None,
        }
    };
    let plain = |p: &syn::Pat| -> Option<String> {
        let mut p = p;
        while let syn::Pat::Reference(r) = p {
            p = &r.pat;
        }
        match p {
            syn::Pat::Ident(pi) if pi.subpat.is_none() => Some(pi.ident.to_string()),
            _ => None,
        }
    };
    let mut out = Vec::new();
    match (pat, elems.len()) {
        (syn::Pat::Tuple(tp), 2) if tp.elems.len() == 2 => {
            for (p, t) in tp.elems.iter().zip(elems.iter()) {
                if let (Some(n), Some(v)) = (plain(p), as_bind(t)) {
                    out.push((n, v));
                }
            }
        }
        (p, 1) => {
            if let (Some(n), Some(v)) = (plain(p), as_bind(&elems[0])) {
                out.push((n, v));
            }
        }
        _ => {}
    }
    out
}

/// Fork patch 0147: `env` without the names `pat` binds (a `for` pattern, a match arm, `if let`).
pub(crate) fn env_without_pat(
    env: &std::collections::HashMap<String, String>,
    pat: &syn::Pat,
) -> std::collections::HashMap<String, String> {
    let mut names = PatNames { names: std::collections::HashSet::new() };
    names.visit_pat(pat);
    // a rebound name also drops its parameter's written type (`param_type_key`)
    env.iter()
        .filter(|(k, _)| !names.names.contains(*k) && !names.names.contains(k.trim_start_matches('\u{1}')))
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect()
}

pub(crate) fn update_receiver_env(
    env: &mut std::collections::HashMap<String, String>,
    name: &str,
    rhs: &syn::Expr,
) {
    env.remove(&param_type_key(name)); // `let xs = ..` shadows the parameter `xs`
    if let Some(path) = rust_bound_callee_path_of(rhs) {
        env.insert(name.to_string(), path);
        return;
    }
    // Fork patch 0147: `let y = x.clone();` / `let y = &mut x;` keep x's binding (it was plain `let y = x;` only).
    if let Some(alias) = alias_source(rhs) {
        if let Some(existing) = env.get(&alias).cloned() {
            env.insert(name.to_string(), existing);
            return;
        }
    }
    // Fork patch 0147: `let ws = Workspace { .. };` -- the local's type is the struct written. The value is the
    // type path behind an `@` (never a callee path); the call graph resolves the method on that written type.
    if let syn::Expr::Struct(s) = rhs {
        if s.qself.is_none() {
            let p = &s.path;
            env.insert(name.to_string(), format!("@{}", quote::quote!(#p).to_string().replace(' ', "")));
            return;
        }
    }
    // `let mut handles = vec![];` / `let s = format!(..);`: the std macro's value type is certain
    if let syn::Expr::Macro(m) = rhs {
        let leaf = m.mac.path.segments.last().map(|s| s.ident.to_string()).unwrap_or_default();
        let ty = match leaf.as_str() {
            "vec" => Some("Vec"),
            "format" => Some("String"),
            _ => None,
        };
        if let Some(t) = ty {
            env.insert(name.to_string(), format!("@{}", t));
            return;
        }
    }
    env.remove(name);
}

/// Fork patch 0147: an expression statement that opens a scope of its own. Loop bodies, `unsafe` blocks and match
/// arms are walked as statement lists on a COPY of the environment (their `let`s bind inside and do not escape; the
/// names their patterns bind leave the copy). They used to be scanned against the outer environment only, so a
/// local declared inside a `for` body or a match arm was never a typed receiver.
pub(crate) fn scan_nested_scope(
    expr: &syn::Expr,
    env: &std::collections::HashMap<String, String>,
    caller_name: &str,
    caller_owner: Option<&str>,
    out: &mut Vec<RustReceiverBindRef>,
) {
    match expr {
        syn::Expr::ForLoop(f) => {
            emit_if_expr_matches(&f.expr, env, caller_name, caller_owner, out);
            let mut inner = env_without_pat(env, &f.pat);
            for (n, v) in for_loop_binds(&f.pat, &f.expr, env) {
                inner.insert(n, v);
            }
            rust_collect_receiver_binds(&f.body.stmts, &mut inner, caller_name, caller_owner, out);
        }
        syn::Expr::While(w) => {
            emit_if_expr_matches(&w.cond, env, caller_name, caller_owner, out);
            let mut inner = match &*w.cond {
                syn::Expr::Let(l) => env_for_pat(env, &l.pat, Some(&l.expr)),
                _ => env.clone(),
            };
            rust_collect_receiver_binds(&w.body.stmts, &mut inner, caller_name, caller_owner, out);
        }
        syn::Expr::Loop(l) => {
            let mut inner = env.clone();
            rust_collect_receiver_binds(&l.body.stmts, &mut inner, caller_name, caller_owner, out);
        }
        syn::Expr::Unsafe(u) => {
            let mut inner = env.clone();
            rust_collect_receiver_binds(&u.block.stmts, &mut inner, caller_name, caller_owner, out);
        }
        syn::Expr::Match(m) => {
            emit_if_expr_matches(&m.expr, env, caller_name, caller_owner, out);
            for arm in m.arms.iter() {
                let mut inner = env_for_pat(env, &arm.pat, Some(&m.expr));
                if let Some((_, guard)) = &arm.guard {
                    emit_if_expr_matches(guard, &inner, caller_name, caller_owner, out);
                }
                match &*arm.body {
                    syn::Expr::Block(b) => {
                        rust_collect_receiver_binds(&b.block.stmts, &mut inner, caller_name, caller_owner, out)
                    }
                    other => emit_if_expr_matches(other, &inner, caller_name, caller_owner, out),
                }
            }
        }
        other => {
            // Closures, etc.: throwaway scan only, snapshot env, no bindings propagate out.
            let mut collector = ReceiverCallCollector {
                env,
                caller_name: caller_name.to_string(),
                caller_owner: caller_owner.map(|s| s.to_string()),
                out: Vec::new(),
            };
            collector.visit_expr(other);
            for b in collector.out {
                if !out.iter().any(|o| o.line == b.line && o.receiver_name == b.receiver_name && o.method == b.method) {
                    out.push(b);
                }
            }
        }
    }
}

/// PVIZ-071 (PASS-21) entry point: threads a bounded local
/// receiver-binding environment through one statement list in source
/// order (sections 10/11), mirroring goextract's walkGoBinds /
/// javaparser_cli's walkJavaBinds / KotlinExtractor.kt's
/// collectReceiverBinds. Separate from `producer_flow::infer_producer_hint`
/// (which decides what counts as a PRODUCER, PVIZ-070), this walks an
/// arbitrary-length CONSUMING function/method body for where a producer's
/// result may be consumed. `let`/reassignment update `env` in place (Rust
/// shadowing is lexical rebinding -- a later `let x = ...` simply replaces
/// the map entry, matching PVIZ-071 section 7's shadowing-safety
/// requirement); `if`/`else` branches are evaluated on independent clones
/// and merged back with agree-or-drop; anything else (loops, match,
/// closures) is scanned for receiver-call evidence against a throwaway
/// snapshot without propagating new bindings back to the outer scope;
/// closures are never descended into (no capture).
pub(crate) fn rust_collect_receiver_binds(
    stmts: &[syn::Stmt],
    env: &mut std::collections::HashMap<String, String>,
    caller_name: &str,
    caller_owner: Option<&str>,
    out: &mut Vec<RustReceiverBindRef>,
) {
    for stmt in stmts {
        match stmt {
            syn::Stmt::Local(local) => {
                // Fork patch 0147: `written` -- the concrete path type of `let x: Foo = ..` (`@Foo`, see
                // update_receiver_env); it decides over the initializer.
                let (name, written) = match &local.pat {
                    syn::Pat::Ident(pi) => (Some(pi.ident.to_string()), None),
                    syn::Pat::Type(pt) => match &*pt.pat {
                        syn::Pat::Ident(pi) => (
                            Some(pi.ident.to_string()),
                            concrete_path_type(&pt.ty, &std::collections::HashSet::new()),
                        ),
                        _ => (None, None),
                    },
                    _ => (None, None),
                };
                if let Some(init) = &local.init {
                    emit_if_expr_matches(&init.expr, env, caller_name, caller_owner, out);
                }
                match (&name, &written) {
                    (Some(n), Some(t)) => {
                        env.insert(n.clone(), format!("@{}", t));
                    }
                    (Some(n), None) => match &local.init {
                        Some(init) => update_receiver_env(env, n, &init.expr),
                        None => {
                            env.remove(n);
                        }
                    },
                    (None, _) => {
                        // fork patch 0147: `let (a, b) = ..` / `let Foo { x, .. } = ..` rebind every name they bind
                        *env = env_without_pat(env, &local.pat);
                        // `let (tx, mut rx) = mpsc::channel(8);`: each plain name holds element `i` of the tuple the
                        // call returns -- `<callee path>#<i>` (after a `?` when the call is unwrapped first)
                        if let (syn::Pat::Tuple(tp), Some(init)) = (&local.pat, &local.init) {
                            if let Some(path) = rust_bound_callee_path_of(&init.expr) {
                                for (i, elem) in tp.elems.iter().enumerate() {
                                    if let syn::Pat::Ident(pi) = elem {
                                        if pi.by_ref.is_none() && pi.subpat.is_none() {
                                            env.insert(pi.ident.to_string(), format!("{}#{}", path, i));
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
            syn::Stmt::Expr(syn::Expr::Assign(assign), _) => {
                emit_if_expr_matches(&assign.right, env, caller_name, caller_owner, out);
                if let syn::Expr::Path(p) = &*assign.left {
                    if p.path.segments.len() == 1 {
                        let name = p.path.segments[0].ident.to_string();
                        update_receiver_env(env, &name, &assign.right);
                    }
                }
            }
            syn::Stmt::Expr(e @ syn::Expr::MethodCall(_), _) => {
                // Fork patch 0147: also a chain that STARTS at the local (`builder.a(1).b(2);` -- the statement is
                // the call of `b`, whose receiver is a call) and calls on locals in its arguments.
                emit_if_expr_matches(e, env, caller_name, caller_owner, out);
            }
            syn::Stmt::Expr(syn::Expr::Return(r), _) => {
                if let Some(e) = r.expr.as_deref() {
                    emit_if_expr_matches(e, env, caller_name, caller_owner, out);
                }
            }
            syn::Stmt::Expr(syn::Expr::If(if_expr), _) => {
                // Fork patch 0147: the condition is read in the outer scope; `if let PAT = ..` rebinds PAT's names
                // in the then-branch.
                emit_if_expr_matches(&if_expr.cond, env, caller_name, caller_owner, out);
                let mut then_env = match &*if_expr.cond {
                    syn::Expr::Let(l) => env_for_pat(env, &l.pat, Some(&l.expr)),
                    _ => env.clone(),
                };
                let then_stmts: Vec<syn::Stmt> = if_expr.then_branch.stmts.clone();
                rust_collect_receiver_binds(&then_stmts, &mut then_env, caller_name, caller_owner, out);
                let mut else_env = env.clone();
                if let Some((_, else_expr)) = &if_expr.else_branch {
                    let else_stmts: Vec<syn::Stmt> = match &**else_expr {
                        syn::Expr::Block(b) => b.block.stmts.clone(),
                        syn::Expr::If(_) => vec![syn::Stmt::Expr((**else_expr).clone(), None)],
                        _ => Vec::new(),
                    };
                    rust_collect_receiver_binds(&else_stmts, &mut else_env, caller_name, caller_owner, out);
                }
                let mut keys: std::collections::HashSet<String> = std::collections::HashSet::new();
                keys.extend(then_env.keys().cloned());
                keys.extend(else_env.keys().cloned());
                env.clear();
                for k in keys {
                    if let (Some(tv), Some(ev)) = (then_env.get(&k), else_env.get(&k)) {
                        if tv == ev {
                            env.insert(k, tv.clone());
                        }
                    }
                }
            }
            syn::Stmt::Expr(syn::Expr::Block(b), _) => {
                let inner_stmts = b.block.stmts.clone();
                rust_collect_receiver_binds(&inner_stmts, env, caller_name, caller_owner, out);
            }
            syn::Stmt::Expr(other, _) => {
                // Loops, match, closures, etc.: no bindings propagate out (fork patch 0147: scan_nested_scope).
                scan_nested_scope(other, env, caller_name, caller_owner, out);
            }
            syn::Stmt::Item(_) | syn::Stmt::Macro(_) => {
                // No durable local-binding effect; never descend into a
                // nested item's own independent scope.
            }
        }
    }
}
