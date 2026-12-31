// SPDX-License-Identifier: AGPL-3.0-only
//! Helpers on syntax nodes: a node's source line, and the callee path of a direct call.

use syn::spanned::Spanned;

pub(crate) fn line_of<T: Spanned>(node: &T) -> u32 {
    node.span().start().line as u32
}

/// `path(...)`/`Type::assoc(...)`-shaped callee identity of an expression,
/// in the EXACT string form `RustCallSite.callee_path` already uses --
/// never a guess, never recursing into nested sub-expressions (bounded
/// exactly like Go's `callIdentity`: only a direct top-level call counts).
pub(crate) fn rust_callee_path_of(expr: &syn::Expr) -> Option<String> {
    match expr {
        syn::Expr::Call(call) => match &*call.func {
            syn::Expr::Path(p) => Some(quote::quote!(#p).to_string().replace(' ', "")),
            _ => None,
        },
        _ => None,
    }
}
