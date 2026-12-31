// SPDX-License-Identifier: AGPL-3.0-only
//! PVIZ-070 (PASS-65): general, conservative return-flow collector for
//! Rust producer evidence (replaces the PASS-19 1-/2-statement shapes).
//!
//! A function is a producer of `T` when EVERY value it can return is
//! syntactically proven to be a `T { .. }` / `Self { .. }` struct literal:
//!
//! * every explicit `return expr` anywhere in the body (closures, async
//!   blocks and nested items have their own control flow and are skipped);
//! * the implicit tail value of the body block, followed through `if`/
//!   `else if`/`else`, `match` arms, plain/unsafe blocks and parentheses.
//!   A tail position that diverges (`return ..`, `panic!`-family macros)
//!   contributes no value; a `;`-terminated tail that can complete normally
//!   (i.e. returns `()`), an `if` without `else`, a loop or a labeled block
//!   makes the function unknown;
//! * a local `x` is followed to its initializer only when it is bound by
//!   exactly ONE simple `let x = <init>` in the body, never reassigned
//!   (`=` or compound `op=`, closures included), and never bound by any
//!   other pattern (parameters, `match`/`if let`/`for` patterns, closure
//!   params, lets inside closures), and only for a read that sits inside
//!   the `let`'s own block AFTER the `let` (so the `let` has executed and
//!   is the binding in scope). This is flow-insensitive on purpose: no
//!   CFG/SSA, so shadowing or reassignment anywhere means unknown.
//!
//! PVIZ-222 (PASS-83) relaxations, each still exact:
//!
//! * a plain `x = <expr>` write (anywhere, closures included) no longer
//!   makes `x` unknown: every such right-hand side is one more value site
//!   of a read of `x` (all must agree); compound `op=` still does;
//! * an unlabeled `loop { .. }` in value position that no `break` can leave
//!   (no labeled `break`, no unlabeled `break` outside a nested loop)
//!   diverges -- it only exits through `return` (value sites) or a panic.
//!
//! PVIZ-222 (PASS-93): a `loop` (labeled or not) in value position whose
//! every leaving `break` carries a value has exactly those values: each
//! `break v` that targets it (unlabeled outside nested loops, or naming its
//! label) is one more value site. A bare `break` (value `()`), a `break` /
//! `continue` naming a label outside the loop, or a macro whose tokens
//! mention `break` / `continue` still make it unknown; closures, async
//! blocks and nested items are separate scopes.
//!
//! Anything the walk cannot classify -- a field, a method-call result, a
//! `?` early return outside a closure, a macro whose tokens contain
//! `return`, `?` or `let` -- yields no evidence (a safe miss, never a
//! guess). Disagreeing leaf types also yield nothing (agree-or-drop).
//!
//! PVIZ-207 (PASS-75): a value may also be a path call (`make()`,
//! `T::new()`, `module::make()`; never a callee bound locally, and never
//! `Self::..` without an impl owner). Such a function yields a
//! `producer_chain` hint carrying its value sites -- the struct-literal
//! types and the callee paths, in the exact `RustCallSite.callee_path`
//! spelling -- instead of a type; rust_call_graph.py proves it (every
//! callee resolves to an internal proven producer and every site agrees
//! on one type) or drops it.

use std::collections::{HashMap, HashSet};

use proc_macro2::{TokenStream, TokenTree};
use syn::visit::Visit;

const MAX_DEPTH: usize = 64;

/// (line, column) source position; ordered.
type Pos = (usize, usize);

fn pos(lc: proc_macro2::LineColumn) -> Pos {
    (lc.line, lc.column)
}

/// One simple `let name = init` in the function's own body.
struct LetSite<'a> {
    init: Option<&'a syn::Expr>,
    /// Span of the block whose statement list holds the `let`.
    scope: (Pos, Pos),
    /// End of the `let` statement.
    end: Pos,
}
const DIVERGING_MACROS: &[&str] = &["panic", "unreachable", "todo", "unimplemented"];

/// Body facts gathered by one flow-insensitive pass.
#[derive(Default)]
struct BodyFacts<'a> {
    /// `return` operands that belong to this function (None = bare `return`).
    returns: Vec<Option<&'a syn::Expr>>,
    /// Simple `let name = init` bindings.
    lets: HashMap<String, Vec<LetSite<'a>>>,
    /// Names bound by any other pattern anywhere in the body.
    other_bindings: HashSet<String>,
    /// Names written by `op=` anywhere in the body.
    assigned: HashSet<String>,
    /// PVIZ-222 (PASS-83): right-hand sides of plain `name = rhs` writes.
    writes: HashMap<String, Vec<&'a syn::Expr>>,
    /// Set when the body has a construct that hides control flow.
    abort: bool,
}

struct BodyCollector<'a> {
    facts: BodyFacts<'a>,
    /// > 0 while inside a closure or async block (own return target).
    nested: usize,
    /// Spans of the blocks enclosing the node being visited.
    blocks: Vec<(Pos, Pos)>,
}

fn single_ident(expr: &syn::Expr) -> Option<String> {
    match expr {
        syn::Expr::Path(p) if p.qself.is_none() && p.path.segments.len() == 1 && p.path.leading_colon.is_none() => {
            Some(p.path.segments[0].ident.to_string())
        }
        _ => None,
    }
}

/// `x` / `mut x` / `x: T` -- the only `let` patterns that bind a tracked local.
fn simple_let_name(pat: &syn::Pat) -> Option<String> {
    match pat {
        syn::Pat::Ident(pi) if pi.subpat.is_none() && pi.by_ref.is_none() => Some(pi.ident.to_string()),
        syn::Pat::Type(pt) => simple_let_name(&pt.pat),
        _ => None,
    }
}

fn tokens_hide_flow(ts: &TokenStream) -> bool {
    for tt in ts.clone() {
        match tt {
            TokenTree::Ident(id) => {
                if id == "return" || id == "let" {
                    return true;
                }
            }
            TokenTree::Punct(p) => {
                if p.as_char() == '?' {
                    return true;
                }
            }
            TokenTree::Group(g) => {
                if tokens_hide_flow(&g.stream()) {
                    return true;
                }
            }
            TokenTree::Literal(_) => {}
        }
    }
    false
}

impl<'a> Visit<'a> for BodyCollector<'a> {
    fn visit_item(&mut self, _node: &'a syn::Item) {
        // Nested items cannot see or return through this function's locals.
    }

    fn visit_block(&mut self, node: &'a syn::Block) {
        let span = node.brace_token.span;
        self.blocks.push((pos(span.open().start()), pos(span.close().end())));
        syn::visit::visit_block(self, node);
        self.blocks.pop();
    }

    fn visit_expr_closure(&mut self, node: &'a syn::ExprClosure) {
        self.nested += 1;
        syn::visit::visit_expr_closure(self, node);
        self.nested -= 1;
    }

    fn visit_expr_async(&mut self, node: &'a syn::ExprAsync) {
        self.nested += 1;
        syn::visit::visit_expr_async(self, node);
        self.nested -= 1;
    }

    fn visit_expr_return(&mut self, node: &'a syn::ExprReturn) {
        if self.nested == 0 {
            self.facts.returns.push(node.expr.as_deref());
        }
        syn::visit::visit_expr_return(self, node);
    }

    fn visit_expr_try(&mut self, node: &'a syn::ExprTry) {
        if self.nested == 0 {
            self.facts.abort = true;
        }
        syn::visit::visit_expr_try(self, node);
    }

    fn visit_macro(&mut self, node: &'a syn::Macro) {
        if self.nested == 0 && tokens_hide_flow(&node.tokens) {
            self.facts.abort = true;
        }
    }

    fn visit_expr_assign(&mut self, node: &'a syn::ExprAssign) {
        if let Some(name) = single_ident(&node.left) {
            self.facts.writes.entry(name).or_default().push(&node.right);
        }
        syn::visit::visit_expr_assign(self, node);
    }

    fn visit_expr_binary(&mut self, node: &'a syn::ExprBinary) {
        let compound = matches!(
            node.op,
            syn::BinOp::AddAssign(_)
                | syn::BinOp::SubAssign(_)
                | syn::BinOp::MulAssign(_)
                | syn::BinOp::DivAssign(_)
                | syn::BinOp::RemAssign(_)
                | syn::BinOp::BitXorAssign(_)
                | syn::BinOp::BitAndAssign(_)
                | syn::BinOp::BitOrAssign(_)
                | syn::BinOp::ShlAssign(_)
                | syn::BinOp::ShrAssign(_)
        );
        if compound {
            if let Some(name) = single_ident(&node.left) {
                self.facts.assigned.insert(name);
            }
        }
        syn::visit::visit_expr_binary(self, node);
    }

    fn visit_local(&mut self, node: &'a syn::Local) {
        match (self.nested, simple_let_name(&node.pat), self.blocks.last().copied()) {
            (0, Some(name), Some(scope)) => {
                let init = node.init.as_ref().map(|i| &*i.expr);
                let end = pos(node.semi_token.spans[0].end());
                self.facts.lets.entry(name).or_default().push(LetSite { init, scope, end });
                if let Some(init) = &node.init {
                    self.visit_expr(&init.expr);
                    if let Some((_, diverge)) = &init.diverge {
                        self.visit_expr(diverge);
                    }
                }
            }
            _ => syn::visit::visit_local(self, node),
        }
    }

    fn visit_pat_ident(&mut self, node: &'a syn::PatIdent) {
        self.facts.other_bindings.insert(node.ident.to_string());
        syn::visit::visit_pat_ident(self, node);
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Via {
    Direct,
    Local,
}

enum Leaf {
    Ty(String, Via),
    /// PVIZ-207 (PASS-75): a path call (callee path, callee_path spelling).
    Call(String),
    Diverges,
}

/// One value site of a `producer_chain` hint.
pub enum ValueSite {
    Ty(String),
    Call(String),
}

/// What `infer_producer_hint` proved: a direct type, or (PVIZ-207) value
/// sites to be chained in Python.
pub enum ProducerFlow {
    Direct(String, &'static str),
    Chain(Vec<ValueSite>),
}

struct Classifier<'a, 'f> {
    facts: &'f BodyFacts<'a>,
    owner: Option<&'f str>,
    following: Vec<String>,
}

pub(crate) fn tokens_mention(ts: &TokenStream, word: &str) -> bool {
    ts.clone().into_iter().any(|tt| match tt {
        TokenTree::Ident(id) => id == word,
        TokenTree::Group(g) => tokens_mention(&g.stream(), word),
        _ => false,
    })
}

/// PVIZ-222 (PASS-93): the `break`s that leave the loop owning `body`
/// (see the module doc). `values` holds each one's operand (None = bare
/// `break`); `escapes` is set by a jump past the loop or an opaque macro.
struct BreakValues<'a> {
    own: Option<String>,
    inner_labels: Vec<String>,
    inner_loops: usize,
    values: Vec<Option<&'a syn::Expr>>,
    escapes: bool,
}

impl<'a> BreakValues<'a> {
    fn targets(&mut self, label: Option<&syn::Lifetime>) -> Option<bool> {
        match label {
            Some(l) => {
                let name = l.ident.to_string();
                if self.own.as_deref() == Some(name.as_str()) {
                    Some(true)
                } else if self.inner_labels.contains(&name) {
                    Some(false)
                } else {
                    None
                }
            }
            None => Some(self.inner_loops == 0),
        }
    }

    fn enter(&mut self, label: Option<&syn::Label>) {
        if let Some(l) = label {
            self.inner_labels.push(l.name.ident.to_string());
        }
    }

    fn leave(&mut self, label: Option<&syn::Label>) {
        if label.is_some() {
            self.inner_labels.pop();
        }
    }
}

impl<'a> Visit<'a> for BreakValues<'a> {
    fn visit_item(&mut self, _node: &'a syn::Item) {}
    fn visit_expr_closure(&mut self, _node: &'a syn::ExprClosure) {}
    fn visit_expr_async(&mut self, _node: &'a syn::ExprAsync) {}
    fn visit_expr_break(&mut self, node: &'a syn::ExprBreak) {
        match self.targets(node.label.as_ref()) {
            Some(true) => self.values.push(node.expr.as_deref()),
            Some(false) => {}
            None => self.escapes = true,
        }
        syn::visit::visit_expr_break(self, node);
    }
    fn visit_expr_continue(&mut self, node: &'a syn::ExprContinue) {
        if node.label.is_some() && self.targets(node.label.as_ref()).is_none() {
            self.escapes = true;
        }
    }
    fn visit_expr_loop(&mut self, node: &'a syn::ExprLoop) {
        self.inner_loops += 1;
        self.enter(node.label.as_ref());
        syn::visit::visit_expr_loop(self, node);
        self.leave(node.label.as_ref());
        self.inner_loops -= 1;
    }
    fn visit_expr_while(&mut self, node: &'a syn::ExprWhile) {
        self.inner_loops += 1;
        self.enter(node.label.as_ref());
        syn::visit::visit_expr_while(self, node);
        self.leave(node.label.as_ref());
        self.inner_loops -= 1;
    }
    fn visit_expr_for_loop(&mut self, node: &'a syn::ExprForLoop) {
        self.inner_loops += 1;
        self.enter(node.label.as_ref());
        syn::visit::visit_expr_for_loop(self, node);
        self.leave(node.label.as_ref());
        self.inner_loops -= 1;
    }
    fn visit_expr_block(&mut self, node: &'a syn::ExprBlock) {
        self.enter(node.label.as_ref());
        syn::visit::visit_expr_block(self, node);
        self.leave(node.label.as_ref());
    }
    fn visit_macro(&mut self, node: &'a syn::Macro) {
        if tokens_mention(&node.tokens, "break") || tokens_mention(&node.tokens, "continue") {
            self.escapes = true;
        }
    }
}

fn is_diverging_macro(mac: &syn::Macro) -> bool {
    mac.path
        .segments
        .last()
        .map(|s| DIVERGING_MACROS.iter().any(|m| s.ident == m))
        .unwrap_or(false)
}

impl<'a, 'f> Classifier<'a, 'f> {
    /// Appends the leaf outcomes of a value-producing expression; false =
    /// at least one possible value is unknown.
    fn value(&mut self, expr: &'a syn::Expr, via: Via, out: &mut Vec<Leaf>, depth: usize) -> bool {
        if depth > MAX_DEPTH {
            return false;
        }
        match expr {
            syn::Expr::Struct(es) => {
                if es.qself.is_some() || es.path.segments.len() != 1 {
                    return false;
                }
                let name = es.path.segments[0].ident.to_string();
                let ty = if name == "Self" {
                    match self.owner {
                        Some(o) => o.to_string(),
                        None => return false,
                    }
                } else {
                    name
                };
                out.push(Leaf::Ty(ty, via));
                true
            }
            syn::Expr::Call(call) => {
                let syn::Expr::Path(p) = &*call.func else {
                    return false;
                };
                if p.qself.is_some() {
                    return false;
                }
                let first = p.path.segments[0].ident.to_string();
                if p.path.segments.len() == 1
                    && (self.facts.lets.contains_key(&first)
                        || self.facts.other_bindings.contains(&first)
                        || self.facts.assigned.contains(&first)
                        || self.facts.writes.contains_key(&first))
                {
                    return false; // a local closure / fn-typed binding
                }
                if first == "Self" && self.owner.is_none() {
                    return false; // trait default / free fn: `Self` is not known
                }
                out.push(Leaf::Call(crate::spans::rust_callee_path_of(expr).unwrap_or_default()));
                true
            }
            syn::Expr::Paren(p) => self.value(&p.expr, via, out, depth + 1),
            syn::Expr::Group(g) => self.value(&g.expr, via, out, depth + 1),
            syn::Expr::Return(_) => {
                out.push(Leaf::Diverges);
                true
            }
            syn::Expr::Macro(m) if is_diverging_macro(&m.mac) => {
                out.push(Leaf::Diverges);
                true
            }
            syn::Expr::Block(b) => b.label.is_none() && self.block(&b.block, via, out, depth + 1),
            syn::Expr::Loop(lp) => {
                // PVIZ-222 (PASS-83 / PASS-93): see the module doc.
                let mut bv = BreakValues {
                    own: lp.label.as_ref().map(|l| l.name.ident.to_string()),
                    inner_labels: Vec::new(),
                    inner_loops: 0,
                    values: Vec::new(),
                    escapes: false,
                };
                bv.visit_block(&lp.body);
                if bv.escapes {
                    return false;
                }
                if bv.values.is_empty() {
                    out.push(Leaf::Diverges);
                    return true;
                }
                for v in bv.values {
                    match v {
                        Some(e) => {
                            if !self.value(e, via, out, depth + 1) {
                                return false;
                            }
                        }
                        None => return false,
                    }
                }
                true
            }
            syn::Expr::Unsafe(u) => self.block(&u.block, via, out, depth + 1),
            syn::Expr::If(ifx) => {
                let Some((_, else_expr)) = &ifx.else_branch else {
                    return false;
                };
                self.block(&ifx.then_branch, via, out, depth + 1) && self.value(else_expr, via, out, depth + 1)
            }
            syn::Expr::Match(m) => {
                if m.arms.is_empty() {
                    return false;
                }
                m.arms.iter().all(|arm| self.value(&arm.body, via, out, depth + 1))
            }
            syn::Expr::Path(p) => {
                let Some(name) = single_ident(expr) else {
                    return false;
                };
                let read = pos(p.path.segments[0].ident.span().start());
                self.local(&name, read, out, depth)
            }
            _ => false,
        }
    }

    fn local(&mut self, name: &str, read: Pos, out: &mut Vec<Leaf>, depth: usize) -> bool {
        if self.following.iter().any(|n| n == name)
            || self.facts.other_bindings.contains(name)
            || self.facts.assigned.contains(name)
        {
            return false;
        }
        let init = match self.facts.lets.get(name).map(|v| v.as_slice()) {
            Some([LetSite { init: Some(init), scope, end }])
                if scope.0 <= read && read <= scope.1 && *end <= read =>
            {
                *init
            }
            _ => return false,
        };
        self.following.push(name.to_string());
        let mut ok = self.value(init, Via::Local, out, depth + 1);
        // PVIZ-222 (PASS-83): every plain re-assignment is a value site too.
        if let Some(rhs_list) = self.facts.writes.get(name) {
            for rhs in rhs_list {
                ok = ok && self.value(rhs, Via::Local, out, depth + 1);
            }
        }
        self.following.pop();
        ok
    }

    /// Leaf outcomes of a block used in value position.
    fn block(&mut self, block: &'a syn::Block, via: Via, out: &mut Vec<Leaf>, depth: usize) -> bool {
        match block.stmts.last() {
            Some(syn::Stmt::Expr(e, None)) => self.value(e, via, out, depth + 1),
            Some(syn::Stmt::Expr(e, Some(_))) => {
                // `;`-terminated: only acceptable when every path diverges.
                let mut inner = Vec::new();
                self.value(e, via, &mut inner, depth + 1)
                    && !inner.is_empty()
                    && inner.iter().all(|l| matches!(l, Leaf::Diverges))
                    && {
                        out.extend(inner);
                        true
                    }
            }
            Some(syn::Stmt::Macro(m)) if is_diverging_macro(&m.mac) => {
                out.push(Leaf::Diverges);
                true
            }
            _ => false,
        }
    }
}

/// Returns `Direct(type_simple, evidence_kind)` when every return path of
/// `sig` / `block` agrees on one constructed, non-generic type, or
/// (PVIZ-207) `Chain(value sites)` when some return value is a path call
/// and every other one is a non-generic struct literal.
pub fn infer_producer_hint<'a>(
    sig: &'a syn::Signature,
    block: &'a syn::Block,
    owner: Option<&str>,
    generic_names: &HashSet<String>,
) -> Option<ProducerFlow> {
    if sig.asyncness.is_some() {
        // The call yields a future, not the constructed value.
        return None;
    }
    let mut collector = BodyCollector { facts: BodyFacts::default(), nested: 0, blocks: Vec::new() };
    for input in &sig.inputs {
        if let syn::FnArg::Typed(pt) = input {
            collector.visit_pat(&pt.pat);
        }
    }
    collector.visit_block(block);
    let facts = collector.facts;
    if facts.abort {
        return None;
    }

    let mut cls = Classifier { facts: &facts, owner, following: Vec::new() };
    let mut leaves = Vec::new();
    for ret in &facts.returns {
        let expr = (*ret)?;
        if !cls.value(expr, Via::Direct, &mut leaves, 0) {
            return None;
        }
    }
    if !cls.block(block, Via::Direct, &mut leaves, 0) {
        return None;
    }

    if leaves.iter().any(|l| matches!(l, Leaf::Call(_))) {
        let mut sites: Vec<ValueSite> = Vec::new();
        let mut seen: HashSet<(bool, String)> = HashSet::new();
        for leaf in &leaves {
            let (is_call, text) = match leaf {
                Leaf::Ty(ty, _) => {
                    if generic_names.contains(ty) {
                        return None;
                    }
                    (false, ty.clone())
                }
                Leaf::Call(path) => {
                    if path.is_empty() {
                        return None;
                    }
                    (true, path.clone())
                }
                Leaf::Diverges => continue,
            };
            if seen.insert((is_call, text.clone())) {
                sites.push(if is_call { ValueSite::Call(text) } else { ValueSite::Ty(text) });
            }
        }
        return Some(ProducerFlow::Chain(sites));
    }

    let mut agreed: Option<&str> = None;
    let mut sites = 0usize;
    let mut via_local = false;
    for leaf in &leaves {
        if let Leaf::Ty(ty, via) = leaf {
            if agreed.map_or(false, |a| a != ty) {
                return None;
            }
            agreed = Some(ty);
            sites += 1;
            via_local |= *via == Via::Local;
        }
    }
    let ty = agreed?;
    if generic_names.contains(ty) {
        return None;
    }
    let kind = if sites > 1 {
        "branch_agreement"
    } else if via_local {
        "local_constructed_return"
    } else {
        "direct_return"
    };
    Some(ProducerFlow::Direct(ty.to_string(), kind))
}
