// SPDX-License-Identifier: AGPL-3.0-only
//! FileVisitor: walks one parsed file and fills a ParsedFile. The `Visit` implementation is in
//! `visitor/visit_impl.rs` (a sibling module, so `visitor` and its `Visit` impl do not depend on each other
//! both ways); the visitor's methods are crate-visible for it.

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
use crate::receiver::*;
#[allow(unused_imports)]
use crate::paths::*;
#[allow(unused_imports)]
use crate::producer_flow;

pub(crate) struct FileVisitor {
    pub(crate) result: ParsedFile,

    // Names of inline `mod` blocks surrounding the node currently being
    // visited. Function/block scopes are deliberately excluded: Rust `self`
    // and `super` resolve against the enclosing module, not a function scope.
    pub(crate) module_stack: Vec<String>,

    // Enclosing impl target type / trait name, pushed while walking an
    // `impl ... { }` or `trait ... { }` block. Used to attribute method
    // call sites to their owning type for PASS-7 caller-symbol identity.
    pub(crate) owner_stack: Vec<String>,

    // Enclosing function/method name + owner, pushed while walking a
    // function/method body. `self.result.calls` entries are only recorded
    // while this stack is non-empty (i.e. inside a known function scope).
    pub(crate) fn_stack: Vec<(String, Option<String>)>,

    // PVIZ-174 (PASS-57): labels of the enclosing bodies (fn/method bodies
    // and const/static initializer blocks), outermost first. Non-empty means
    // an item being visited is block-local, not a module-scope item. Kept
    // separate from fn_stack, which also gates call-site recording.
    pub(crate) body_stack: Vec<String>,

    // PVIZ-242 (PASS-93): receiver facts of each fn_stack entry (pushed and
    // popped with it) and the generics of the enclosing impl/trait blocks.
    pub(crate) recv_stack: Vec<RecvCtx>,
    pub(crate) generics_stack: Vec<syn::Generics>,
    // FW-11 (pass F02): one LetFrame per fn_stack entry.
    pub(crate) frames: Vec<LetFrame>,
    // method-chain receivers currently summarized at their chain's own depth (MAX_RECV_CHAIN)
    pub(crate) recv_chain: u32,
}

impl FileVisitor {
    pub(crate) fn new(filename: &str, loc_code: i32, module_path: Option<String>) -> Self {
        Self {
            result: ParsedFile {
                ok: true,
                parse_status: "ok".to_string(),
                error: None,
                problems: Vec::new(),
                module_path,

                use_statements: Vec::new(),
                mod_declarations: Vec::new(),
                functions: Vec::new(),
                structs: Vec::new(),
                enums: Vec::new(),
                traits: Vec::new(),
                impls: Vec::new(),
                type_aliases: Vec::new(),

                consts: Vec::new(),
                string_consts: Vec::new(),
                statics: Vec::new(),
                extern_crates: Vec::new(),
                macro_calls: Vec::new(),
                calls: Vec::new(),
                producer_hints: Vec::new(),
                receiver_binds: Vec::new(),

                attributes: Vec::new(),
                doc: Vec::new(),
                cfg: Vec::new(),
                has_macro_use: false,
                is_lib: filename == "lib.rs",
                is_main: filename == "main.rs",
                is_mod: filename == "mod.rs",
                loc_code,
            },
            module_stack: Vec::new(),
            owner_stack: Vec::new(),
            fn_stack: Vec::new(),
            body_stack: Vec::new(),
            recv_stack: Vec::new(),
            generics_stack: Vec::new(),
            frames: Vec::new(),
            recv_chain: 0,
        }
    }

    pub(crate) fn is_pub(vis: &Visibility) -> bool {
        matches!(vis, Visibility::Public(_))
    }

    pub(crate) fn vis_string(vis: &Visibility) -> Option<String> {
        // Helpful for pub(crate), pub(super), etc.
        // Best-effort stringification.
        let s = quote::quote!(#vis).to_string();
        let ss = s.trim().to_string();
        if ss.is_empty() || ss == "()" {
            None
        } else {
            Some(ss)
        }
    }

    pub(crate) fn extract_all_attributes(attrs: &[Attribute]) -> Vec<String> {
        attrs.iter().map(|attr| quote::quote!(#attr).to_string()).collect()
    }

    pub(crate) fn extract_doc_lines(attrs: &[Attribute]) -> Vec<String> {
        // syn 2.x: Attribute::parse_meta is gone; use attr.meta directly.
        let mut out = Vec::new();
        for a in attrs {
            // #[doc = "something"]
            if !a.path().is_ident("doc") {
                continue;
            }
            match &a.meta {
                syn::Meta::NameValue(nv) => {
                    if let syn::Expr::Lit(expr_lit) = &nv.value {
                        if let syn::Lit::Str(ls) = &expr_lit.lit {
                            let v = ls.value();
                            if !v.trim().is_empty() {
                                out.push(v);
                            }
                        }
                    }
                }
                _ => {}
            }
        }
        out
    }

    pub(crate) fn extract_cfg(attrs: &[Attribute]) -> Vec<String> {
        let mut out = Vec::new();
        for a in attrs {
            if a.path().is_ident("cfg") || a.path().is_ident("cfg_attr") {
                let s = quote::quote!(#a).to_string();
                let ss = s.trim().to_string();
                if !ss.is_empty() {
                    out.push(ss);
                }
            }
        }
        out
    }

    pub(crate) fn extract_derives(attrs: &[Attribute]) -> Vec<String> {
        // syn 2.x: Attribute::parse_meta is gone; use attr.meta directly.
        let mut out = Vec::new();
        for attr in attrs {
            if !attr.path().is_ident("derive") {
                continue;
            }

            let list = match &attr.meta {
                syn::Meta::List(l) => l,
                _ => continue,
            };

            // Parse derive(Foo, bar::Baz) robustly
            let parsed = list.parse_args_with(
                syn::punctuated::Punctuated::<syn::Path, syn::Token![,]>::parse_terminated,
            );

            if let Ok(paths) = parsed {
                for p in paths {
                    let s = quote::quote!(#p).to_string();
                    let ss = s.trim().to_string();
                    if !ss.is_empty() {
                        out.push(ss);
                    }
                }
            } else {
                // Fallback: tokenize split
                let raw = list.tokens.to_string();
                for part in raw.split(',') {
                    let clean = part.trim();
                    if !clean.is_empty() {
                        out.push(clean.to_string());
                    }
                }
            }
        }
        out
    }

    pub(crate) fn is_test_attrs(attrs: &[Attribute]) -> bool {
        // #[test], #[tokio::test], #[rstest], etc.
        // We use string match — cheap and surprisingly effective.
        for a in attrs {
            let s = quote::quote!(#a).to_string();
            let ss = s.replace(' ', "");
            if ss.contains("#[test]")
                || ss.contains("#[tokio::test]")
                || ss.contains("#[async_std::test]")
                || ss.contains("#[rstest]")
            {
                return true;
            }
        }
        false
    }

    pub(crate) fn lexical_module_path(&self) -> Vec<String> {
        self.module_stack.clone()
    }

    /// PVIZ-174 (PASS-57): (`in_fn`, `fn_scope`) for an item declared here.
    pub(crate) fn body_scope(&self) -> (bool, Option<String>) {
        if self.body_stack.is_empty() {
            (false, None)
        } else {
            (true, Some(self.body_stack.join("/")))
        }
    }

    /// Body label of a function/method: "name" or "Owner::name".
    /// Parameters (a receiver as `self`) and return type of one signature;
    /// shared by free functions and (PVIZ-188, PASS-73) impl methods.
    pub(crate) fn sig_params_and_return(sig: &syn::Signature) -> (Vec<RustFnParam>, Option<String>) {
        let mut params: Vec<RustFnParam> = Vec::new();
        for arg in sig.inputs.iter() {
            match arg {
                syn::FnArg::Receiver(rcv) => {
                    params.push(RustFnParam {
                        pat: "self".to_string(),
                        ty: quote::quote!(#rcv).to_string(),
                    });
                }
                syn::FnArg::Typed(pat_ty) => {
                    params.push(RustFnParam {
                        pat: Self::tokens_to_string(&*pat_ty.pat),
                        ty: Self::tokens_to_string(&*pat_ty.ty),
                    });
                }
            }
        }

        let return_type = match &sig.output {
            ReturnType::Default => None,
            ReturnType::Type(_, ty) => Some(quote::quote!(#ty).to_string()),
        };

        (params, return_type)
    }

    /// `<T: X>` text of a signature's own generics, None when empty.
    pub(crate) fn sig_generics(sig: &syn::Signature) -> Option<String> {
        let s = Self::tokens_to_string(&sig.generics);
        let ss = s.trim().to_string();
        if ss.is_empty() || ss == "<>" {
            None
        } else {
            Some(ss)
        }
    }

    /// PVIZ-184 (PASS-73): enclosing body path of the current caller when
    /// it is a block-local fn (`body_stack` minus the caller's own label).
    pub(crate) fn caller_scope(&self) -> Option<String> {
        if self.body_stack.len() > 1 {
            Some(self.body_stack[..self.body_stack.len() - 1].join("/"))
        } else {
            None
        }
    }

    pub(crate) fn body_label(name: &str, owner: Option<&str>) -> String {
        match owner {
            Some(o) => format!("{}::{}", o.replace(' ', ""), name),
            None => name.to_string(),
        }
    }

    /// PVIZ-174 (PASS-57): walk a const/static initializer as a body scope,
    /// so `use`/items inside `const _: () = { .. };` are captured and
    /// flagged `in_fn`. Call sites are not attributed to an enclosing
    /// function from here (fn_stack is suspended), so a const block never
    /// changes any function's call evidence.
    pub(crate) fn visit_initializer_block(&mut self, label: String, expr: &syn::Expr) {
        let saved_fns = std::mem::take(&mut self.fn_stack);
        let saved_frames = std::mem::take(&mut self.frames);
        let saved_recv = std::mem::take(&mut self.recv_stack);
        self.body_stack.push(label);
        self.visit_expr(expr);
        self.body_stack.pop();
        self.fn_stack = saved_fns;
        self.frames = saved_frames;
        self.recv_stack = saved_recv;
    }

    pub(crate) fn push_use_statement(
        &mut self,
        path: String,
        alias: Option<String>,
        is_glob: bool,
        is_pub: bool,
        vis: Option<String>,
    ) {
        self.result.use_statements.push(RustUseStatement {
            path,
            alias,
            is_glob,
            is_pub,
            vis,
            lexical_module_path: self.lexical_module_path(),
            lexical_scope_known: true,
            in_fn: !self.body_stack.is_empty(),
            fn_scope: self.body_scope().1,
        });
    }

    pub(crate) fn extract_use_tree(
        &mut self,
        tree: &UseTree,
        is_pub: bool,
        vis: Option<String>,
        prefix: &str,
    ) {
        match tree {
            UseTree::Path(path) => {
                let new_prefix = if prefix.is_empty() {
                    path.ident.to_string()
                } else {
                    format!("{}::{}", prefix, path.ident)
                };
                self.extract_use_tree(&path.tree, is_pub, vis, &new_prefix);
            }
            UseTree::Name(name) => {
                let full_path = if prefix.is_empty() {
                    name.ident.to_string()
                } else {
                    format!("{}::{}", prefix, name.ident)
                };
                self.push_use_statement(full_path, None, false, is_pub, vis);
            }
            UseTree::Rename(rename) => {
                let full_path = if prefix.is_empty() {
                    rename.ident.to_string()
                } else {
                    format!("{}::{}", prefix, rename.ident)
                };
                self.push_use_statement(
                    full_path,
                    Some(rename.rename.to_string()),
                    false,
                    is_pub,
                    vis,
                );
            }
            UseTree::Glob(_) => {
                self.push_use_statement(prefix.to_string(), None, true, is_pub, vis);
            }
            UseTree::Group(group) => {
                for tree in &group.items {
                    self.extract_use_tree(tree, is_pub, vis.clone(), prefix);
                }
            }
        }
    }

    pub(crate) fn fields_from_syn_fields(fields: &syn::Fields) -> Vec<RustField> {
        match fields {
            syn::Fields::Named(named) => named
                .named
                .iter()
                .map(|f| RustField {
                    name: f.ident.as_ref().map(|i| i.to_string()),
                    ty: Some(Self::tokens_to_string(&f.ty)),
                    attrs: Self::extract_all_attributes(&f.attrs),
                    doc: Self::extract_doc_lines(&f.attrs),
                })
                .collect(),
            syn::Fields::Unnamed(unnamed) => unnamed
                .unnamed
                .iter()
                .map(|f| RustField {
                    name: None,
                    ty: Some(Self::tokens_to_string(&f.ty)),
                    attrs: Self::extract_all_attributes(&f.attrs),
                    doc: Self::extract_doc_lines(&f.attrs),
                })
                .collect(),
            syn::Fields::Unit => Vec::new(),
        }
    }

    pub(crate) fn type_to_string(ty: &Type) -> String {
        quote::quote!(#ty).to_string()
    }

    /// PVIZ-067 (PASS-19): bare type-parameter identifiers declared on a
    /// function/impl's own generics clause (e.g. `<T>` -> {"T"}), so
    /// `producer_flow::infer_producer_hint` can reject a "constructed type" that is
    /// actually an unresolved generic parameter rather than a concrete
    /// owned type.
    pub(crate) fn generic_param_names(generics: &syn::Generics) -> std::collections::HashSet<String> {
        generics
            .params
            .iter()
            .filter_map(|p| match p {
                syn::GenericParam::Type(tp) => Some(tp.ident.to_string()),
                _ => None,
            })
            .collect()
    }

    /// PViz Pass 6 fix: `quote::quote!(#expr.field)` is not token
    /// interpolation of `expr.field`'s value — `quote!` only substitutes a
    /// bare `#variable`, so `#f.ty` interpolates `f` (the whole node) and
    /// then emits the literal text `.ty` afterwards. Every call site needing
    /// the stringified contents of a specific sub-node must bind that
    /// sub-node to its own variable first (as this helper does) rather than
    /// writing `#parent.field` inline.
    pub(crate) fn tokens_to_string<T: quote::ToTokens>(node: &T) -> String {
        quote::quote!(#node).to_string()
    }

    pub(crate) fn line_of<T: Spanned>(node: &T) -> u32 {
        crate::spans::line_of(node)
    }

    // ---- FW-08/FW-09/FW-11 (pass F02) registration evidence ---------------

    pub(crate) fn pos_of<T: Spanned>(node: &T) -> [u32; 2] {
        let s = node.span().start();
        [s.line as u32, s.column as u32]
    }

    /// [line, col] of a call's callee name token.
    pub(crate) fn call_key(e: &syn::Expr) -> Option<[u32; 2]> {
        match e {
            syn::Expr::Call(c) => Some(match &*c.func {
                syn::Expr::Path(p) => match p.path.segments.last() {
                    Some(seg) => Self::pos_of(&seg.ident),
                    None => Self::pos_of(&*c.func),
                },
                other => Self::pos_of(other),
            }),
            syn::Expr::MethodCall(m) => Some(Self::pos_of(&m.method)),
            _ => None,
        }
    }

    /// `x`, `(x)`, `x.await`, `x?` -> x
    pub(crate) fn strip(e: &syn::Expr) -> &syn::Expr {
        match e {
            syn::Expr::Paren(p) => Self::strip(&p.expr),
            syn::Expr::Await(a) => Self::strip(&a.base),
            syn::Expr::Try(t) => Self::strip(&t.expr),
            syn::Expr::Group(g) => Self::strip(&g.expr),
            other => other,
        }
    }

    pub(crate) fn frame_for(sig: &syn::Signature) -> LetFrame {
        let mut names = PatNames { names: std::collections::HashSet::new() };
        for input in &sig.inputs {
            if let syn::FnArg::Typed(pt) = input {
                names.visit_pat(&pt.pat);
            }
        }
        let mut scope = std::collections::HashMap::new();
        for n in names.names {
            scope.insert(n, None);
        }
        LetFrame { scopes: vec![scope], ..Default::default() }
    }

    pub(crate) fn closure_ordinal(&mut self, c: &syn::ExprClosure) -> Option<u32> {
        let p = Self::pos_of(c);
        let frame = self.frames.last_mut()?;
        if let Some(n) = frame.closures.get(&(p[0], p[1])) {
            return Some(*n);
        }
        frame.next_closure += 1;
        let n = frame.next_closure;
        frame.closures.insert((p[0], p[1]), n);
        Some(n)
    }

    /// Phase 7: a module-scope const / static whose value is a string literal (`const BASE: &str = "..";`).
    pub(crate) fn string_const(&mut self, ident: &syn::Ident, expr: &syn::Expr) {
        if self.body_scope().0 {
            return;
        }
        if let syn::Expr::Lit(l) = Self::strip(expr) {
            if let syn::Lit::Str(s) = &l.lit {
                let (v, truncated) = Self::bounded(s.value());
                if !truncated {
                    self.result.string_consts.push(RustStringConst {
                        name: ident.to_string(),
                        module: self.module_stack.join("::"),
                        value: v,
                    });
                }
            }
        }
    }

    pub(crate) fn bounded(s: String) -> (String, bool) {
        if s.len() <= MAX_ARG_TEXT {
            return (s, false);
        }
        let mut end = MAX_ARG_TEXT;
        while !s.is_char_boundary(end) {
            end -= 1;
        }
        (s[..end].to_string(), true)
    }

    pub(crate) fn summarize_arg(&mut self, e: &syn::Expr, index: usize, depth: u32) -> RustArg {
        let mut a = RustArg {
            index, kind: "other".to_string(), value: None, truncated: false, name: None, closure: None,
            args: Vec::new(), recv: None, line: 0, col: 0, binding: None,
        };
        match Self::strip(e) {
            syn::Expr::Lit(l) => match &l.lit {
                syn::Lit::Str(s) => {
                    let (v, t) = Self::bounded(s.value());
                    a.kind = "str".into();
                    a.value = Some(v);
                    a.truncated = t;
                }
                syn::Lit::Int(i) => { a.kind = "int".into(); a.value = Some(i.to_string()); }
                syn::Lit::Float(f) => { a.kind = "float".into(); a.value = Some(f.to_string()); }
                syn::Lit::Bool(b) => { a.kind = "bool".into(); a.value = Some(b.value.to_string()); }
                syn::Lit::Char(c) => { a.kind = "char".into(); a.value = Some(c.value().to_string()); }
                other => { a.value = Some(Self::bounded(Self::tokens_to_string(other)).0); }
            },
            syn::Expr::Path(p) if p.qself.is_none() => {
                a.kind = "path".into();
                a.value = Some(quote::quote!(#p).to_string().replace(' ', ""));
                a.binding = self.recv_binding_of(e);
            }
            syn::Expr::Closure(c) => {
                a.kind = "closure".into();
                a.closure = self.closure_ordinal(c);
            }
            syn::Expr::Call(c) => {
                a.kind = "call".into();
                if let syn::Expr::Path(p) = &*c.func {
                    a.value = Some(quote::quote!(#p).to_string().replace(' ', ""));
                }
                let k = Self::call_key(Self::strip(e)).unwrap_or([0, 0]);
                a.line = k[0];
                a.col = k[1];
                if depth < MAX_ARG_DEPTH {
                    for (i, x) in c.args.iter().take(MAX_CALL_ARGS).enumerate() {
                        let sub = self.summarize_arg(x, i, depth + 1);
                        a.args.push(sub);
                    }
                }
            }
            syn::Expr::MethodCall(m) => {
                a.kind = "method_call".into();
                a.name = Some(m.method.to_string());
                let k = Self::pos_of(&m.method);
                a.line = k[0];
                a.col = k[1];
                if depth < MAX_ARG_DEPTH {
                    for (i, x) in m.args.iter().take(MAX_CALL_ARGS).enumerate() {
                        let sub = self.summarize_arg(x, i, depth + 1);
                        a.args.push(sub);
                    }
                    let same_depth = self.recv_chain < MAX_RECV_CHAIN;
                    if same_depth {
                        self.recv_chain += 1;
                    }
                    let r = self.summarize_arg(&m.receiver, 0, if same_depth { depth } else { depth + 1 });
                    if same_depth {
                        self.recv_chain -= 1;
                    }
                    a.recv = Some(Box::new(r));
                }
            }
            syn::Expr::Macro(m) => {
                a.kind = "macro".into();
                let path = Self::tokens_to_string(&m.mac.path).replace(' ', "");
                // Phase 7 (2026-12-02): the arguments of `format!` (its format string first), for URLs
                if depth < MAX_ARG_DEPTH
                    && matches!(path.as_str(), "format" | "std::format" | "::std::format" | "alloc::format")
                {
                    let parser = syn::punctuated::Punctuated::<syn::Expr, syn::Token![,]>::parse_terminated;
                    if let Ok(list) = m.mac.parse_body_with(parser) {
                        for (i, x) in list.iter().take(MAX_CALL_ARGS).enumerate() {
                            let sub = self.summarize_arg(x, i, depth + 1);
                            a.args.push(sub);
                        }
                    }
                }
                a.value = Some(path);
            }
            syn::Expr::Reference(r) => {
                a.kind = "ref".into();
                if depth < MAX_ARG_DEPTH {
                    let sub = self.summarize_arg(&r.expr, 0, depth + 1);
                    a.recv = Some(Box::new(sub));
                }
            }
            other => {
                a.value = Some(Self::bounded(Self::tokens_to_string(other)).0);
            }
        }
        a
    }

    pub(crate) fn summarize_args<'a, I: Iterator<Item = &'a syn::Expr>>(&mut self, args: I) -> (Vec<RustArg>, usize) {
        let all: Vec<&syn::Expr> = args.collect();
        let mut out = Vec::new();
        for (i, x) in all.iter().take(MAX_CALL_ARGS).enumerate() {
            let a = self.summarize_arg(x, i, 1);
            out.push(a);
        }
        let total = if all.len() > MAX_CALL_ARGS { all.len() } else { 0 };
        (out, total)
    }

    /// The visible `let` binding of a single-identifier receiver.
    pub(crate) fn recv_binding_of(&self, e: &syn::Expr) -> Option<[u32; 2]> {
        let name = match Self::strip(e) {
            syn::Expr::Path(p) if p.qself.is_none() && p.path.leading_colon.is_none() && p.path.segments.len() == 1 => {
                p.path.segments[0].ident.to_string()
            }
            _ => return None,
        };
        let frame = self.frames.last()?;
        for scope in frame.scopes.iter().rev() {
            if let Some(v) = scope.get(&name) {
                return *v;
            }
        }
        None
    }
}
