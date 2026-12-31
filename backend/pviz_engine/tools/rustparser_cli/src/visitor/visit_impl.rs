// SPDX-License-Identifier: AGPL-3.0-only
//! The syn `Visit` implementation of FileVisitor (see ../visitor.rs).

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
use crate::paths::*;
#[allow(unused_imports)]
use crate::producer_flow;
#[allow(unused_imports)]
use crate::receiver::*;

/// Accuracy overhaul (DYNAMIC calls): where the called value of a non-path callee comes from (see
/// `RustCallSite.callee_value`); None for a closure literal (known code) and every other shape.
fn callee_value_kind(e: &syn::Expr) -> Option<String> {
    match e {
        syn::Expr::Paren(p) => callee_value_kind(&p.expr),
        syn::Expr::Group(g) => callee_value_kind(&g.expr),
        syn::Expr::Field(_) => Some("field".to_string()),
        syn::Expr::Index(_) => Some("container".to_string()),
        syn::Expr::Call(_) | syn::Expr::MethodCall(_) => Some("call_result".to_string()),
        _ => None,
    }
}
#[allow(unused_imports)]
use crate::visitor::FileVisitor;

/// Phase 4 audit G2: macros whose arguments are ordinary expressions (format string and values, the two
/// sides of an assertion, the elements of a `vec!`). Their bodies are token streams, which the visitor
/// never entered: a call written there (`println!("{}", f())`, `assert_eq!(f(), 1)`) was in no count.
/// Only these names: an arbitrary macro's tokens are its own language, and reading them as expressions
/// would invent calls.
const EXPR_ARG_MACROS: &[&str] = &[
    "println", "print", "eprintln", "eprint", "format", "format_args", "write", "writeln", "panic",
    "assert", "assert_eq", "assert_ne", "debug_assert", "debug_assert_eq", "debug_assert_ne", "vec", "dbg",
    "unreachable", "todo", "unimplemented", "matches", "trace", "debug", "info", "warn", "error", "log",
    "anyhow", "bail", "ensure", "eyre", "format_err", "try", "r#try",
];

/// An item-position macro invocation whose brace-delimited body parses COMPLETELY as Rust items -- the
/// item-forwarding macros crates use to gate code by feature (`cfg_rt! { pub fn spawn() {..} }` with
/// `macro_rules! cfg_rt { ($($item:item)*) => { $( #[cfg(feature = "rt")] $item )* } }`), `pin_project! { struct .. }`.
/// The items are what the macro emits. A body that is a DSL (`lazy_static!`, `bitflags!`, `cfg_if!`) does not
/// parse as items and gives None; so does a `macro_rules!` definition. The parsed items are kept for the life of
/// the process (one source file per process), like the expression-macro bodies below.
fn forwarded_items(mac: &syn::Macro) -> Option<&'static Vec<syn::Item>> {
    if !matches!(mac.delimiter, syn::MacroDelimiter::Brace(_)) {
        return None;
    }
    let parsed = mac.parse_body_with(|input: syn::parse::ParseStream| {
        let mut out: Vec<syn::Item> = Vec::new();
        while !input.is_empty() {
            out.push(input.parse::<syn::Item>()?);
        }
        Ok(out)
    });
    match parsed {
        Ok(items) if !items.is_empty() && !items.iter().any(|i| matches!(i, syn::Item::Verbatim(_))) => {
            Some(Box::leak(Box::new(items)))
        }
        _ => None,
    }
}

/// The impl-item counterpart: `impl Handle { cfg_rt! { pub fn spawn(..) {..} } }`.
fn forwarded_impl_items(mac: &syn::Macro) -> Option<&'static Vec<ImplItem>> {
    if !matches!(mac.delimiter, syn::MacroDelimiter::Brace(_)) {
        return None;
    }
    let parsed = mac.parse_body_with(|input: syn::parse::ParseStream| {
        let mut out: Vec<ImplItem> = Vec::new();
        while !input.is_empty() {
            out.push(input.parse::<ImplItem>()?);
        }
        Ok(out)
    });
    match parsed {
        Ok(items) if !items.is_empty() && !items.iter().any(|i| matches!(i, ImplItem::Verbatim(_))) => {
            Some(Box::leak(Box::new(items)))
        }
        _ => None,
    }
}

/// The methods of an impl, those inside item-forwarding macros included (nested ones too).
fn impl_fns<'a>(items: &'a [ImplItem], out: &mut Vec<&'a ImplItemFn>, depth: usize) {
    for item in items {
        match item {
            ImplItem::Fn(m) => out.push(m),
            ImplItem::Macro(m) if depth < 4 => {
                if let Some(inner) = forwarded_impl_items(&m.mac) {
                    impl_fns(inner, out, depth + 1);
                }
            }
            _ => {}
        }
    }
}

impl<'ast> Visit<'ast> for FileVisitor {
    fn visit_impl_item_macro(&mut self, node: &'ast syn::ImplItemMacro) {
        if let Some(items) = forwarded_impl_items(&node.mac) {
            for item in items.iter() {
                self.visit_impl_item(item);
            }
        }
    }

    fn visit_macro(&mut self, node: &'ast syn::Macro) {
        let name = node.path.segments.last().map(|s| s.ident.to_string()).unwrap_or_default();
        if !EXPR_ARG_MACROS.contains(&name.as_str()) {
            return;
        }
        // Leading expressions separated by `,` (or `;`: `vec![value; len]`); whatever does not parse as an
        // expression (the pattern of `matches!`) ends the list and is skipped.
        let parsed = node.parse_body_with(|input: syn::parse::ParseStream| {
            let mut out: Vec<syn::Expr> = Vec::new();
            while !input.is_empty() {
                match input.parse::<syn::Expr>() {
                    Ok(e) => out.push(e),
                    Err(_) => break,
                }
                if input.peek(syn::Token![,]) {
                    input.parse::<syn::Token![,]>()?;
                } else if input.peek(syn::Token![;]) {
                    input.parse::<syn::Token![;]>()?;
                } else {
                    break;
                }
            }
            let _rest: proc_macro2::TokenStream = input.parse()?;
            Ok(out)
        });
        if let Ok(exprs) = parsed {
            // The visitor borrows its nodes for 'ast and these are parsed here: kept for the life of the
            // process (one source file per process, a few small expressions per macro).
            let kept: &'ast Vec<syn::Expr> = Box::leak(Box::new(exprs));
            for e in kept.iter() {
                self.visit_expr(e);
            }
        }
    }

    fn visit_file(&mut self, node: &'ast File) {
        // File-level attrs (doc/cfg) are useful for “module behavior”
        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
        self.result.doc.extend(Self::extract_doc_lines(&node.attrs));
        self.result.cfg.extend(Self::extract_cfg(&node.attrs));
        syn::visit::visit_file(self, node);
    }

    fn visit_item_use(&mut self, node: &'ast ItemUse) {
        let is_pub = Self::is_pub(&node.vis);
        let vis = Self::vis_string(&node.vis);
        self.extract_use_tree(&node.tree, is_pub, vis, "");
    }

    fn visit_item_mod(&mut self, node: &'ast ItemMod) {
        let is_pub = Self::is_pub(&node.vis);
        let is_inline = node.content.is_some();

        self.result.mod_declarations.push(RustModDeclaration {
            name: node.ident.to_string(),
            is_pub,
            is_inline,
            vis: Self::vis_string(&node.vis),
            attrs: Self::extract_all_attributes(&node.attrs),
            doc: Self::extract_doc_lines(&node.attrs),
            cfg: Self::extract_cfg(&node.attrs),
        });

        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));

        // Do not delegate this item to syn's default visitor after entering an
        // inline module: it would walk the child items a second time and
        // duplicate every captured use statement. Instead, maintain the module
        // stack explicitly and visit the children exactly once.
        if let Some((_, items)) = &node.content {
            self.module_stack.push(node.ident.to_string());
            for item in items {
                self.visit_item(item);
            }
            self.module_stack.pop();
        }
    }

    fn visit_item_fn(&mut self, node: &'ast ItemFn) {
        let is_pub = Self::is_pub(&node.vis);
        let is_async = node.sig.asyncness.is_some();
        let is_unsafe = node.sig.unsafety.is_some();
        let is_const = node.sig.constness.is_some();

        let (params, return_type) = Self::sig_params_and_return(&node.sig);

        let generics = {
            let s = Self::tokens_to_string(&node.sig.generics);
            let ss = s.trim().to_string();
            if ss.is_empty() || ss == "<>" {
                None
            } else {
                Some(ss)
            }
        };

        let where_clause = node
            .sig
            .generics
            .where_clause
            .as_ref()
            .map(|wc| quote::quote!(#wc).to_string());

        let attrs = Self::extract_all_attributes(&node.attrs);
        let doc = Self::extract_doc_lines(&node.attrs);
        let cfg = Self::extract_cfg(&node.attrs);
        let is_test = Self::is_test_attrs(&node.attrs);

        self.result.functions.push(RustFunction {
            name: node.sig.ident.to_string(),
            is_pub,
            is_async,
            is_unsafe,
            is_const,
            vis: Self::vis_string(&node.vis),
            params,
            return_type,
            generics,
            where_clause,
            attrs,
            doc,
            cfg,
            is_test,
            lexical_module_path: self.lexical_module_path(),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });

        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));

        {
            let generic_names = Self::generic_param_names(&node.sig.generics);
            if let Some(flow) = producer_flow::infer_producer_hint(&node.sig, &node.block, None, &generic_names) {
                let scope = self.body_scope().1;
                self.result.producer_hints.push(RustProducerHint::from_flow(
                    flow, node.sig.ident.to_string(), None, scope, false,
                ));
            }
        }

        {
            let mut env = std::collections::HashMap::new();
            seed_param_types(&node.sig, &mut env);
            rust_collect_receiver_binds(
                &node.block.stmts, &mut env, &node.sig.ident.to_string(), None,
                &mut self.result.receiver_binds,
            );
        }

        // Capture ItemUse declarations nested in function blocks, and walk
        // the body for call-expression evidence (PASS-7 / PVIZ-034). The
        // lexical module is still represented solely by module_stack.
        self.fn_stack.push((node.sig.ident.to_string(), None));
        self.frames.push(Self::frame_for(&node.sig));
        self.recv_stack.push(recv_ctx(&node.sig, &node.block, None, false));
        self.body_stack.push(node.sig.ident.to_string());
        syn::visit::visit_item_fn(self, node);
        self.body_stack.pop();
        self.recv_stack.pop();
        self.fn_stack.pop();
        self.frames.pop();
    }

    fn visit_item_struct(&mut self, node: &'ast ItemStruct) {
        let is_pub = Self::is_pub(&node.vis);

        let derives = Self::extract_derives(&node.attrs);
        let attrs = Self::extract_all_attributes(&node.attrs);
        let doc = Self::extract_doc_lines(&node.attrs);
        let cfg = Self::extract_cfg(&node.attrs);

        let fields = Self::fields_from_syn_fields(&node.fields);

        let generics = {
            let s = Self::tokens_to_string(&node.generics);
            let ss = s.trim().to_string();
            if ss.is_empty() || ss == "<>" {
                None
            } else {
                Some(ss)
            }
        };

        self.result.structs.push(RustStruct {
            name: node.ident.to_string(),
            is_pub,
            vis: Self::vis_string(&node.vis),
            generics,
            fields,
            derives,
            attrs,
            doc,
            cfg,
            lexical_module_path: self.lexical_module_path(),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });

        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
    }

    fn visit_item_enum(&mut self, node: &'ast ItemEnum) {
        let is_pub = Self::is_pub(&node.vis);

        let derives = Self::extract_derives(&node.attrs);
        let attrs = Self::extract_all_attributes(&node.attrs);
        let doc = Self::extract_doc_lines(&node.attrs);
        let cfg = Self::extract_cfg(&node.attrs);

        let generics = {
            let s = Self::tokens_to_string(&node.generics);
            let ss = s.trim().to_string();
            if ss.is_empty() || ss == "<>" {
                None
            } else {
                Some(ss)
            }
        };

        let mut variants = Vec::new();
        for v in node.variants.iter() {
            let (kind, fields) = match &v.fields {
                syn::Fields::Unit => (Some("unit".to_string()), Vec::new()),
                syn::Fields::Unnamed(_) => (
                    Some("tuple".to_string()),
                    Self::fields_from_syn_fields(&v.fields),
                ),
                syn::Fields::Named(_) => (
                    Some("struct".to_string()),
                    Self::fields_from_syn_fields(&v.fields),
                ),
            };
            variants.push(RustEnumVariant {
                name: v.ident.to_string(),
                kind,
                fields,
                attrs: Self::extract_all_attributes(&v.attrs),
                doc: Self::extract_doc_lines(&v.attrs),
            });
        }

        self.result.enums.push(RustEnum {
            name: node.ident.to_string(),
            is_pub,
            vis: Self::vis_string(&node.vis),
            generics,
            variants,
            derives,
            attrs,
            doc,
            cfg,
            lexical_module_path: self.lexical_module_path(),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });

        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
    }

    fn visit_item_trait(&mut self, node: &'ast ItemTrait) {
        let is_pub = Self::is_pub(&node.vis);
        let is_unsafe = node.unsafety.is_some();

        let mut methods = Vec::new();
        for item in node.items.iter() {
            if let syn::TraitItem::Fn(m) = item {
                methods.push(RustTraitMethod {
                    name: m.sig.ident.to_string(),
                    sig: Some(Self::tokens_to_string(&m.sig)),
                    has_default: m.default.is_some(),
                });
            }
        }

        let supertraits: Vec<String> = node
            .supertraits
            .iter()
            .map(|b| quote::quote!(#b).to_string())
            .collect();

        let attrs = Self::extract_all_attributes(&node.attrs);
        let doc = Self::extract_doc_lines(&node.attrs);
        let cfg = Self::extract_cfg(&node.attrs);

        self.result.traits.push(RustTrait {
            name: node.ident.to_string(),
            is_pub,
            is_unsafe,
            vis: Self::vis_string(&node.vis),
            methods,
            supertraits,
            lexical_module_path: self.lexical_module_path(),
            attrs,
            doc,
            cfg,
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });

        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));

        // Default traversal reaches default-method bodies and nested local
        // items without altering the enclosing module stack.
        self.owner_stack.push(node.ident.to_string());
        self.generics_stack.push(node.generics.clone());
        syn::visit::visit_item_trait(self, node);
        self.generics_stack.pop();
        self.owner_stack.pop();
    }

    fn visit_trait_item_fn(&mut self, node: &'ast TraitItemFn) {
        if let Some(block) = &node.default {
            let owner = self.owner_stack.last().cloned();
            // PVIZ-207 (PASS-75): a default method's body is a producer like
            // any fn body; `Self` (the implementing type) is never resolved.
            let generic_names = Self::generic_param_names(&node.sig.generics);
            if let Some(flow) = producer_flow::infer_producer_hint(&node.sig, block, None, &generic_names) {
                let scope = self.body_scope().1;
                self.result.producer_hints.push(RustProducerHint::from_flow(
                    flow, node.sig.ident.to_string(), owner.clone(), scope, true,
                ));
            }
            let label = Self::body_label(&node.sig.ident.to_string(), owner.as_deref());
            let ctx = recv_ctx(&node.sig, block, self.generics_stack.last(), true);
            self.fn_stack.push((node.sig.ident.to_string(), owner));
            self.frames.push(Self::frame_for(&node.sig));
            self.recv_stack.push(ctx);
            self.body_stack.push(label);
            syn::visit::visit_trait_item_fn(self, node);
            self.body_stack.pop();
            self.recv_stack.pop();
            self.fn_stack.pop();
            self.frames.pop();
        } else {
            syn::visit::visit_trait_item_fn(self, node);
        }
    }

    fn visit_item_impl(&mut self, node: &'ast ItemImpl) {
        let target = Self::type_to_string(&*node.self_ty);

        let trait_name = node
            .trait_
            .as_ref()
            .map(|(_, path, _)| quote::quote!(#path).to_string());

        let is_unsafe = node.unsafety.is_some();

        let generics = {
            let s = Self::tokens_to_string(&node.generics);
            let ss = s.trim().to_string();
            if ss.is_empty() || ss == "<>" {
                None
            } else {
                Some(ss)
            }
        };

        let where_clause = node
            .generics
            .where_clause
            .as_ref()
            .map(|wc| quote::quote!(#wc).to_string());

        let mut methods = Vec::new();
        let mut fns: Vec<&ImplItemFn> = Vec::new();
        impl_fns(&node.items, &mut fns, 0);
        for m in fns {
            {
                let (params, return_type) = Self::sig_params_and_return(&m.sig);
                methods.push(RustImplMethod {
                    name: m.sig.ident.to_string(),
                    sig: Some(Self::tokens_to_string(&m.sig)),
                    // impl method visibility is only meaningful in inherent impls (still parseable)
                    is_pub: matches!(m.vis, Visibility::Public(_)),
                    attrs: Self::extract_all_attributes(&m.attrs),
                    params,
                    return_type,
                    generics: Self::sig_generics(&m.sig),
                });
            }
        }

        let assoc_types: Vec<(String, String)> = node
            .items
            .iter()
            .filter_map(|it| match it {
                ImplItem::Type(t) => Some((t.ident.to_string(), Self::type_to_string(&t.ty))),
                _ => None,
            })
            .collect();

        let target_for_owner_stack = target.clone();

        self.result.impls.push(RustImpl {
            assoc_types,
            target,
            trait_name,
            methods,
            is_unsafe,
            generics,
            where_clause,
            lexical_module_path: self.lexical_module_path(),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });

        // Visit associated method bodies so local item imports retain their
        // surrounding inline-module scope, and so call-expression evidence
        // inside each method is attributed to its owning impl target.
        self.owner_stack.push(target_for_owner_stack);
        self.generics_stack.push(node.generics.clone());
        syn::visit::visit_item_impl(self, node);
        self.generics_stack.pop();
        self.owner_stack.pop();
    }

    fn visit_impl_item_fn(&mut self, node: &'ast ImplItemFn) {
        let owner = self.owner_stack.last().cloned();

        {
            let generic_names = Self::generic_param_names(&node.sig.generics);
            if let Some(flow) =
                producer_flow::infer_producer_hint(&node.sig, &node.block, owner.as_deref(), &generic_names)
            {
                let scope = self.body_scope().1;
                self.result.producer_hints.push(RustProducerHint::from_flow(
                    flow, node.sig.ident.to_string(), owner.clone(), scope, false,
                ));
            }
        }

        {
            let mut env = std::collections::HashMap::new();
            seed_param_types(&node.sig, &mut env);
            rust_collect_receiver_binds(
                &node.block.stmts, &mut env, &node.sig.ident.to_string(), owner.as_deref(),
                &mut self.result.receiver_binds,
            );
        }

        let label = Self::body_label(&node.sig.ident.to_string(), owner.as_deref());
        let ctx = recv_ctx(&node.sig, &node.block, self.generics_stack.last(), false);
        self.fn_stack.push((node.sig.ident.to_string(), owner));
        self.frames.push(Self::frame_for(&node.sig));
        self.recv_stack.push(ctx);
        self.body_stack.push(label);
        syn::visit::visit_impl_item_fn(self, node);
        self.body_stack.pop();
        self.recv_stack.pop();
        self.fn_stack.pop();
        self.frames.pop();
    }

    fn visit_item_type(&mut self, node: &'ast ItemType) {
        let is_pub = Self::is_pub(&node.vis);
        let target = Self::tokens_to_string(&*node.ty);

        let generics = {
            let s = Self::tokens_to_string(&node.generics);
            let ss = s.trim().to_string();
            if ss.is_empty() || ss == "<>" {
                None
            } else {
                Some(ss)
            }
        };

        self.result.type_aliases.push(RustTypeAlias {
            name: node.ident.to_string(),
            is_pub,
            vis: Self::vis_string(&node.vis),
            target,
            generics,
            attrs: Self::extract_all_attributes(&node.attrs),
            doc: Self::extract_doc_lines(&node.attrs),
            cfg: Self::extract_cfg(&node.attrs),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });

        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
    }

    fn visit_item_const(&mut self, node: &'ast ItemConst) {
        self.result.consts.push(RustConst {
            name: node.ident.to_string(),
            is_pub: Self::is_pub(&node.vis),
            vis: Self::vis_string(&node.vis),
            ty: Some(Self::type_to_string(&node.ty)),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });
        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
        self.string_const(&node.ident, &node.expr);
        self.visit_initializer_block(format!("{{const {}}}", node.ident), &node.expr);
    }

    fn visit_item_static(&mut self, node: &'ast ItemStatic) {
        // syn 2.x: ItemStatic.mutability is StaticMutability, not Option<...>
        self.result.statics.push(RustStatic {
            name: node.ident.to_string(),
            is_pub: Self::is_pub(&node.vis),
            vis: Self::vis_string(&node.vis),
            ty: Some(Self::type_to_string(&node.ty)),
            is_mut: matches!(node.mutability, syn::StaticMutability::Mut(_)),
            in_fn: self.body_scope().0,
            fn_scope: self.body_scope().1,
        });
        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
        if !matches!(node.mutability, syn::StaticMutability::Mut(_)) {
            self.string_const(&node.ident, &node.expr);
        }
        self.visit_initializer_block(format!("{{static {}}}", node.ident), &node.expr);
    }

    fn visit_item_extern_crate(&mut self, node: &'ast ItemExternCrate) {
        self.result.extern_crates.push(RustExternCrate {
            name: node.ident.to_string(),
            rename: node.rename.as_ref().map(|(_, id)| id.to_string()),
        });
        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
    }

    fn visit_item_macro(&mut self, node: &'ast ItemMacro) {
        // Captures macro invocations like foo!{...}
        let path = Self::tokens_to_string(&node.mac.path);
        let ss = path.trim().to_string();
        if !ss.is_empty() {
            self.result.macro_calls.push(RustMacroCall { path: ss });
        }
        self.result.attributes.extend(Self::extract_all_attributes(&node.attrs));
        // `cfg_rt! { pub fn spawn() {..} }`: the items an item-forwarding macro emits (not a `macro_rules!`)
        if node.ident.is_none() {
            if let Some(items) = forwarded_items(&node.mac) {
                for item in items.iter() {
                    self.visit_item(item);
                }
            }
        }
    }

    fn visit_expr_call(&mut self, node: &'ast ExprCall) {
        if let Some((caller_name, caller_owner)) = self.fn_stack.last().cloned() {
            let callee_path = if let syn::Expr::Path(p) = &*node.func {
                Some(quote::quote!(#p).to_string().replace(' ', ""))
            } else {
                None
            };
            // PVIZ-242 (PASS-93): a type-parameter qualifier (`T::m`,
            // `<T as Trait>::m`).
            let generic_of = |ty_path: Option<&syn::Path>| -> Option<Vec<String>> {
                let p = ty_path?;
                if p.leading_colon.is_some() || p.segments.is_empty()
                    || !matches!(p.segments[0].arguments, syn::PathArguments::None)
                {
                    return None;
                }
                let head = p.segments[0].ident.to_string();
                self.recv_stack.last().and_then(|c| c.generic_bounds.get(&head).cloned())
            };
            let generic = match &*node.func {
                syn::Expr::Path(p) => match &p.qself {
                    Some(q) => match &*q.ty {
                        syn::Type::Path(tp) if tp.qself.is_none() && tp.path.segments.len() == 1 => {
                            generic_of(Some(&tp.path))
                        }
                        _ => None,
                    },
                    None if p.path.segments.len() == 2 => generic_of(Some(&p.path)),
                    None => None,
                },
                _ => None,
            };
            // PVIZ-242 (PASS-93): `<Ty as Trait>::m` / `<Ty>::m`.
            let (qself_type, qself_trait) = match &*node.func {
                syn::Expr::Path(p) if p.qself.is_some() => {
                    let q = p.qself.as_ref().unwrap();
                    let ty = Self::tokens_to_string(&*q.ty);
                    let tr = if q.position > 0 {
                        let segs: Vec<String> =
                            p.path.segments.iter().take(q.position).map(|s| Self::tokens_to_string(s)).collect();
                        let lead = if p.path.leading_colon.is_some() { "::" } else { "" };
                        Some(format!("{}{}", lead, segs.join("::")))
                    } else {
                        None
                    };
                    (Some(ty), tr)
                }
                _ => (None, None),
            };
            // FW-08/FW-09 (pass F02): argument facts + callee column.
            let (args, args_total) = self.summarize_args(node.args.iter());
            let pos = match &*node.func {
                syn::Expr::Path(p) => p.path.segments.last().map_or([0, 0], |seg| Self::pos_of(&seg.ident)),
                other => Self::pos_of(other),
            };
            let callee_value = if callee_path.is_none() { callee_value_kind(&node.func) } else { None };
            self.result.calls.push(RustCallSite {
                kind: "call".to_string(),
                caller_name,
                caller_owner,
                caller_scope: self.caller_scope(),
                callee_path,
                callee_value,
                method_name: None,
                receiver: None,
                line: Self::line_of(node),
                lexical_module_path: self.lexical_module_path(),
                receiver_bounds: Vec::new(),
                receiver_param_type: None,
                caller_trait_default: self.recv_stack.last().map_or(false, |c| c.trait_default),
                qself_type,
                qself_trait,
                generic_qualifier: generic.is_some(),
                qualifier_bounds: generic.unwrap_or_default(),
                pos,
                args,
                args_total,
                recv_call: None,
                recv_binding: None,
            });
        }
        syn::visit::visit_expr_call(self, node);
    }

    fn visit_expr_method_call(&mut self, node: &'ast ExprMethodCall) {
        if let Some((caller_name, caller_owner)) = self.fn_stack.last().cloned() {
            let receiver = Some(Self::tokens_to_string(&*node.receiver).replace(' ', ""));
            // PVIZ-242 (PASS-93): a generic / dyn / impl-trait parameter receiver.
            let receiver_bounds = match &*node.receiver {
                syn::Expr::Path(p)
                    if p.qself.is_none() && p.path.leading_colon.is_none() && p.path.segments.len() == 1 =>
                {
                    let n = p.path.segments[0].ident.to_string();
                    self.recv_stack.last().and_then(|c| c.bounds.get(&n).cloned()).unwrap_or_default()
                }
                _ => Vec::new(),
            };
            // CR02 (D-RS1): a concrete-typed parameter receiver.
            let receiver_param_type = match &*node.receiver {
                syn::Expr::Path(p)
                    if p.qself.is_none() && p.path.leading_colon.is_none() && p.path.segments.len() == 1 =>
                {
                    let n = p.path.segments[0].ident.to_string();
                    self.recv_stack.last().and_then(|c| c.param_types.get(&n).cloned())
                }
                _ => None,
            };
            // FW-08/FW-09/FW-11 (pass F02): argument facts, callee column,
            // the call receiver (fluent chains) and the receiver's `let`.
            let (args, args_total) = self.summarize_args(node.args.iter());
            let stripped = Self::strip(&node.receiver);
            let recv_call = if matches!(stripped, syn::Expr::Call(_) | syn::Expr::MethodCall(_)) {
                Some(Box::new(self.summarize_arg(stripped, 0, MAX_ARG_DEPTH)))
            } else {
                None
            };
            let recv_binding = self.recv_binding_of(&node.receiver);
            self.result.calls.push(RustCallSite {
                kind: "method_call".to_string(),
                caller_name,
                caller_owner,
                caller_scope: self.caller_scope(),
                callee_path: None,
                callee_value: None,
                method_name: Some(node.method.to_string()),
                receiver,
                line: Self::line_of(node),
                lexical_module_path: self.lexical_module_path(),
                receiver_bounds,
                receiver_param_type,
                caller_trait_default: self.recv_stack.last().map_or(false, |c| c.trait_default),
                qself_type: None,
                qself_trait: None,
                generic_qualifier: false,
                qualifier_bounds: Vec::new(),
                pos: Self::pos_of(&node.method),
                args,
                args_total,
                recv_call,
                recv_binding,
            });
        }
        syn::visit::visit_expr_method_call(self, node);
    }

    // FW-11 (pass F02): lexical `let` scopes of fn bodies.
    fn visit_block(&mut self, node: &'ast syn::Block) {
        let tracked = !self.frames.is_empty();
        if tracked {
            self.frames.last_mut().unwrap().scopes.push(std::collections::HashMap::new());
        }
        syn::visit::visit_block(self, node);
        if tracked {
            self.frames.last_mut().unwrap().scopes.pop();
        }
    }

    fn visit_local(&mut self, node: &'ast syn::Local) {
        syn::visit::visit_local(self, node);
        if self.frames.is_empty() {
            return;
        }
        let mut pat = &node.pat;
        while let syn::Pat::Type(pt) = pat {
            pat = &pt.pat;
        }
        let init_key = node.init.as_ref().and_then(|i| {
            if i.diverge.is_some() { None } else { Self::call_key(Self::strip(&i.expr)) }
        });
        let mut names = PatNames { names: std::collections::HashSet::new() };
        names.visit_pat(&node.pat);
        let single = match pat {
            syn::Pat::Ident(pi) if pi.subpat.is_none() => Some(pi.ident.to_string()),
            _ => None,
        };
        let frame = self.frames.last_mut().unwrap();
        if let Some(scope) = frame.scopes.last_mut() {
            for n in names.names {
                let v = if Some(&n) == single.as_ref() { init_key } else { None };
                scope.insert(n, v);
            }
        }
    }

    fn visit_expr_closure(&mut self, node: &'ast syn::ExprClosure) {
        if self.frames.is_empty() {
            syn::visit::visit_expr_closure(self, node);
            return;
        }
        let _ = self.closure_ordinal(node);
        let mut names = PatNames { names: std::collections::HashSet::new() };
        for p in &node.inputs {
            names.visit_pat(p);
        }
        let mut scope = std::collections::HashMap::new();
        for n in names.names {
            scope.insert(n, None);
        }
        self.frames.last_mut().unwrap().scopes.push(scope);
        syn::visit::visit_expr_closure(self, node);
        self.frames.last_mut().unwrap().scopes.pop();
    }

    fn visit_attribute(&mut self, node: &'ast syn::Attribute) {
        let attr_str = quote::quote!(#node).to_string();
        if attr_str.contains("macro_use") {
            self.result.has_macro_use = true;
        }
        syn::visit::visit_attribute(self, node);
    }
}
