// SPDX-License-Identifier: AGPL-3.0-only
//! Unit tests.

#[allow(unused_imports)]
use syn::visit::Visit;

#[allow(unused_imports)]
use crate::model::*;
#[allow(unused_imports)]
use crate::parse::*;
#[allow(unused_imports)]
use crate::paths::*;
#[allow(unused_imports)]
use crate::visitor::FileVisitor;

fn parse_fixture(source: &str) -> ParsedFile {
    let syntax = syn::parse_file(source).expect("fixture should parse");
    let mut visitor = FileVisitor::new("fixture.rs", source.lines().count() as i32, None);
    visitor.visit_file(&syntax);
    visitor.result
}

#[test]
fn records_scope_for_nested_inline_module_imports() {
    let parsed = parse_fixture(
        r#"
        mod outer {
            mod inner {
                use self::local::{A, B};
                use super::OUTER_VALUE;
                use super::super::ROOT_VALUE;
            }
        }
        "#,
    );

    let rows: Vec<(&str, Vec<String>, bool)> = parsed
        .use_statements
        .iter()
        .map(|use_stmt| {
            (
                use_stmt.path.as_str(),
                use_stmt.lexical_module_path.clone(),
                use_stmt.lexical_scope_known,
            )
        })
        .collect();

    let expected_scope = vec!["outer".to_string(), "inner".to_string()];
    assert!(rows.contains(&("self::local::A", expected_scope.clone(), true)));
    assert!(rows.contains(&("self::local::B", expected_scope.clone(), true)));
    assert!(rows.contains(&("super::OUTER_VALUE", expected_scope.clone(), true)));
    assert!(rows.contains(&("super::super::ROOT_VALUE", expected_scope, true)));
}

// PVIZ-120 (PASS-53): function-local `use` is flagged, module-scope is not.
#[test]
fn function_local_use_is_flagged_in_fn() {
    let parsed = parse_fixture(
        r#"
        use crate::top::A;
        mod m {
            use crate::t::B;
            fn f() { use crate::t::T; }
            impl X { fn g(&self) { use crate::u::U; } }
            trait Q { fn d() { use crate::v::V; } fn e(); }
            fn h() { mod inner { use crate::w::W; } }
        }
        "#,
    );
    let rows: Vec<(&str, bool)> = parsed
        .use_statements
        .iter()
        .map(|u| (u.path.as_str(), u.in_fn))
        .collect();
    assert!(rows.contains(&("crate::top::A", false)));
    assert!(rows.contains(&("crate::t::B", false)));
    assert!(rows.contains(&("crate::t::T", true)));
    assert!(rows.contains(&("crate::u::U", true)));
    assert!(rows.contains(&("crate::v::V", true)));
    assert!(rows.contains(&("crate::w::W", true)));
    let json = serde_json::to_string(&parsed.use_statements).unwrap();
    assert_eq!(json.matches("\"in_fn\":true").count(), 4);
    assert!(!json.contains("\"in_fn\":false"));
}

// PVIZ-174 (PASS-57): items inside fn bodies / const blocks carry in_fn +
// fn_scope; module-scope items carry neither; calls stay fn-attributed.
#[test]
fn function_local_items_are_flagged_with_fn_scope() {
    let parsed = parse_fixture(
        r#"
        pub trait Top { fn t(&self); }
        pub struct S;
        mod m {
            pub struct Inner;
            fn f() {
                trait L { fn l(&self); }
                struct Loc;
                enum E { A }
                impl L for Loc { fn l(&self) { helper(); } }
                fn nested() { struct Deep; }
            }
            impl Inner { fn g(&self) { impl crate::Top for crate::S { fn t(&self) {} } } }
        }
        const _: () = { use crate::k::K; impl Top for u8 { fn t(&self) {} } };
        static ST: u8 = { struct InStatic; 0 };
        "#,
    );
    let tr: Vec<(&str, bool, Option<&str>)> = parsed
        .traits
        .iter()
        .map(|t| (t.name.as_str(), t.in_fn, t.fn_scope.as_deref()))
        .collect();
    assert!(tr.contains(&("Top", false, None)));
    assert!(tr.contains(&("L", true, Some("f"))));
    let st: Vec<(&str, bool, Option<&str>)> = parsed
        .structs
        .iter()
        .map(|t| (t.name.as_str(), t.in_fn, t.fn_scope.as_deref()))
        .collect();
    assert!(st.contains(&("S", false, None)));
    assert!(st.contains(&("Inner", false, None)));
    assert!(st.contains(&("Loc", true, Some("f"))));
    assert!(st.contains(&("Deep", true, Some("f/nested"))));
    assert!(st.contains(&("InStatic", true, Some("{static ST}"))));
    let loc = parsed.structs.iter().find(|s| s.name == "Loc").unwrap();
    assert_eq!(loc.lexical_module_path, vec!["m".to_string()]);
    assert!(parsed.enums.iter().any(|e| e.name == "E" && e.in_fn));
    let im: Vec<(Option<&str>, &str, bool, Option<&str>)> = parsed
        .impls
        .iter()
        .map(|i| (i.trait_name.as_deref(), i.target.as_str(), i.in_fn, i.fn_scope.as_deref()))
        .collect();
    assert!(im.contains(&(Some("L"), "Loc", true, Some("f"))));
    assert!(im.contains(&(Some("crate :: Top"), "crate :: S", true, Some("Inner::g"))));
    assert!(im.contains(&(Some("Top"), "u8", true, Some("{const _}"))));
    assert!(im.contains(&(None, "Inner", false, None)));
    let fns: Vec<(&str, bool, Option<&str>)> = parsed
        .functions
        .iter()
        .map(|f| (f.name.as_str(), f.in_fn, f.fn_scope.as_deref()))
        .collect();
    assert!(fns.contains(&("f", false, None)));
    assert!(fns.contains(&("nested", true, Some("f"))));
    let k = parsed.use_statements.iter().find(|u| u.path == "crate::k::K").unwrap();
    assert!(k.in_fn);
    assert_eq!(k.fn_scope.as_deref(), Some("{const _}"));
    // call attribution unchanged: helper() is called by L::l in impl body
    assert!(parsed
        .calls
        .iter()
        .any(|c| c.callee_path.as_deref() == Some("helper") && c.caller_name == "l"));
    let json = serde_json::to_string(&parsed.traits).unwrap();
    assert!(!json.contains("\"in_fn\":false"));
    assert!(!json.contains("\"fn_scope\":null"));
}

// PVIZ-188 (PASS-73): impl methods carry params (receiver as `self`),
// return type and own generics; PVIZ-184: calls made inside a
// block-local fn name the enclosing body in `caller_scope`.
#[test]
fn impl_method_signatures_and_local_caller_scope() {
    let parsed = parse_fixture(
        r#"
        pub struct Report;
        impl Report {
            pub fn render<W: Write>(&self, s: &Sig, w: W) -> Meta { top(); Meta }
            fn bare() {}
        }
        fn top() {}
        fn outer() {
            fn helper() { helper2(); }
            fn helper2() {}
            helper();
        }
        "#,
    );
    let render = &parsed.impls[0].methods[0];
    assert_eq!(render.name, "render");
    let ps: Vec<(&str, &str)> = render.params.iter().map(|p| (p.pat.as_str(), p.ty.as_str())).collect();
    assert_eq!(ps, vec![("self", "& self"), ("s", "& Sig"), ("w", "W")]);
    assert_eq!(render.return_type.as_deref(), Some("Meta"));
    assert_eq!(render.generics.as_deref(), Some("< W : Write >"));
    let bare = &parsed.impls[0].methods[1];
    assert!(bare.params.is_empty() && bare.return_type.is_none() && bare.generics.is_none());
    let json = serde_json::to_string(&parsed.impls).unwrap();
    assert!(!json.contains("\"return_type\":null"));
    let calls: Vec<(&str, &str, Option<&str>)> = parsed
        .calls
        .iter()
        .filter_map(|c| c.callee_path.as_deref().map(|p| (p, c.caller_name.as_str(), c.caller_scope.as_deref())))
        .collect();
    assert!(calls.contains(&("top", "render", None)));
    assert!(calls.contains(&("helper2", "helper", Some("outer"))));
    assert!(calls.contains(&("helper", "outer", None)));
    let cj = serde_json::to_string(&parsed.calls).unwrap();
    assert_eq!(cj.matches("caller_scope").count(), 1);
}

// PVIZ-222 (PASS-83): plain same-type re-assignments are agreeing value
// sites; a break-free `loop` diverges; a different type, a compound
// write or a `break` out of the loop still drops the hint.
#[test]
fn producer_reassignment_and_loop_bounds() {
    let parsed = parse_fixture(
        r#"
        pub struct A; pub struct B;
        pub fn same(c: bool) -> A { let mut s = A {}; if c { s = A {}; } s }
        pub fn other(c: bool) -> A { let mut s = A {}; if c { s = B {}; } s }
        pub fn closure_write() -> A { let mut s = A {}; let mut f = || { s = B {}; }; f(); s }
        pub fn looped(c: bool) -> A { loop { if c { return A {}; } } }
        pub fn looped_inner(c: bool) -> A { loop { for _ in 0..1 { break; } if c { return A {}; } } }
        pub fn looped_break(c: bool) -> A { loop { if c { break; } return A {}; } }
        pub fn looped_label(c: bool) -> A { 'o: loop { loop { break 'o; } } }
        "#,
    );
    let by_name = |n: &str| parsed.producer_hints.iter().find(|h| h.func_name == n);
    assert_eq!(by_name("same").unwrap().type_simple, "A");
    assert!(by_name("other").is_none());
    assert!(by_name("closure_write").is_none());
    assert_eq!(by_name("looped").unwrap().evidence_kind, "direct_return");
    assert_eq!(by_name("looped_inner").unwrap().type_simple, "A");
    assert!(by_name("looped_break").is_none());
    assert!(by_name("looped_label").is_none());
}

// PVIZ-222 (PASS-93): `loop` values are its `break` operands.
#[test]
fn producer_loop_break_values() {
    let parsed = parse_fixture(
        r#"
        pub struct A; pub struct B;
        pub fn lb(c: bool) -> A { loop { if c { break A {}; } } }
        pub fn lb_local(c: bool) -> A { let x = loop { if c { break A {}; } }; x }
        pub fn lb_label(c: bool) -> A { 'o: loop { loop { if c { break 'o A {}; } break; } } }
        pub fn lb_inner_label(c: bool) -> A { loop { 'i: loop { break 'i; } if c { break A {}; } } }
        pub fn lb_two(c: bool) -> A { loop { if c { break A {}; } break A {}; } }
        pub fn lb_disagree(c: bool) -> A { loop { if c { break A {}; } break B {}; } }
        pub fn lb_bare(c: bool) -> A { loop { if c { break; } return A {}; } }
        pub fn lb_chain(c: bool) -> A { loop { if c { break make(); } } }
        pub fn lb_macro(c: bool) -> A { loop { m!(break); if c { break A {}; } } }
        pub fn lb_closure(c: bool) -> A { loop { let f = || loop { break 1; }; if c { break A {}; } } }
        pub fn make() -> A { A {} }
        "#,
    );
    let by_name = |n: &str| parsed.producer_hints.iter().find(|h| h.func_name == n);
    assert_eq!(by_name("lb").unwrap().evidence_kind, "direct_return");
    assert_eq!(by_name("lb").unwrap().type_simple, "A");
    assert_eq!(by_name("lb_local").unwrap().evidence_kind, "local_constructed_return");
    assert_eq!(by_name("lb_label").unwrap().type_simple, "A");
    assert_eq!(by_name("lb_inner_label").unwrap().type_simple, "A");
    assert_eq!(by_name("lb_two").unwrap().evidence_kind, "branch_agreement");
    assert!(by_name("lb_disagree").is_none());
    assert!(by_name("lb_bare").is_none());
    assert_eq!(by_name("lb_chain").unwrap().evidence_kind, "producer_chain");
    assert!(by_name("lb_macro").is_none());
    assert_eq!(by_name("lb_closure").unwrap().type_simple, "A");
}

// PVIZ-242 (PASS-93): call-site scope, receiver bounds, trait-default
// callers and qualified-self callees.
#[test]
fn call_site_dispatch_facts() {
    let parsed = parse_fixture(
        r#"
        mod inner {
            pub fn g<T: Tr + Clone>(x: &T, y: &dyn Tr2, z: impl Tr3, w: Box<dyn Tr>) {
                x.m(); y.m(); z.m(); w.m();
            }
        }
        pub fn h<T>(x: T, s: T) where T: crate::a::Tr { x.m(); let s = 1; s.m(); }
        pub fn k(x: &dyn Tr, q: &dyn Tr) { let f = |x: u8| x.m(); f(1); mac!(q); q.m(); println!("{}", x); x.m(); }
        pub trait Tr { fn m(&self) {} fn d(&self) { self.m(); Self::m(self); } }
        impl<U: Tr> Wrap<U> { fn run(&self, u: &U) { u.m(); <U as Tr>::m(u); <Wrap<U>>::new(); U::m(u); } }
        pub fn gen<V>() where V: Tr { V::make(); V::a::b(); }
        "#,
    );
    let calls: Vec<&RustCallSite> = parsed.calls.iter().collect();
    let mc = |caller: &str, recv: &str| -> Vec<Vec<String>> {
        calls
            .iter()
            .filter(|c| c.caller_name == caller && c.receiver.as_deref() == Some(recv))
            .map(|c| c.receiver_bounds.clone())
            .collect()
    };
    assert_eq!(mc("g", "x"), vec![vec!["Tr".to_string(), "Clone".to_string()]]);
    assert_eq!(mc("g", "y"), vec![vec!["Tr2".to_string()]]);
    assert_eq!(mc("g", "z"), vec![vec!["Tr3".to_string()]]);
    assert_eq!(mc("g", "w"), vec![Vec::<String>::new()]);
    assert_eq!(mc("h", "x"), vec![vec!["crate :: a :: Tr".to_string()]]);
    assert_eq!(mc("h", "s"), vec![Vec::<String>::new()]);
    assert!(mc("k", "x").iter().all(|b| b.is_empty()));
    assert_eq!(mc("k", "q"), vec![Vec::<String>::new()]);
    assert_eq!(mc("run", "u"), vec![vec!["Tr".to_string()]]);
    let g = calls.iter().find(|c| c.caller_name == "g").unwrap();
    assert_eq!(g.lexical_module_path, vec!["inner".to_string()]);
    let d: Vec<_> = calls.iter().filter(|c| c.caller_name == "d").collect();
    assert_eq!(d.len(), 2);
    assert!(d.iter().all(|c| c.caller_trait_default));
    assert!(calls.iter().filter(|c| c.caller_name != "d").all(|c| !c.caller_trait_default));
    let q: Vec<_> = calls.iter().filter(|c| c.qself_type.is_some()).collect();
    assert_eq!(q.len(), 2);
    assert_eq!((q[0].qself_type.as_deref(), q[0].qself_trait.as_deref()), (Some("U"), Some("Tr")));
    assert_eq!((q[1].qself_type.as_deref(), q[1].qself_trait.as_deref()), (Some("Wrap < U >"), None));
    assert!(q[0].generic_qualifier && !q[1].generic_qualifier);
    assert_eq!(q[0].qualifier_bounds, vec!["Tr".to_string()]);
    let path = |caller: &str, callee: &str| calls.iter().find(|c| c.caller_name == caller && c.callee_path.as_deref() == Some(callee)).unwrap();
    assert!(path("run", "U::m").generic_qualifier);
    assert_eq!(path("gen", "V::make").qualifier_bounds, vec!["Tr".to_string()]);
    assert!(!path("gen", "V::a::b").generic_qualifier);
    let json = serde_json::to_string(&parsed.calls).unwrap();
    assert_eq!(json.matches("lexical_module_path").count(), parsed.calls.len());
}

// PVIZ-222 (PASS-83): trait methods report whether a default body exists.
#[test]
fn trait_methods_report_default_bodies() {
    let parsed = parse_fixture(
        r#"
        pub trait Factory {
            fn build(&self) -> u8 { 1 }
            fn required(&self) -> u8;
        }
        "#,
    );
    let t = &parsed.traits[0];
    let by_name = |n: &str| t.methods.iter().find(|m| m.name == n).unwrap();
    assert!(by_name("build").has_default);
    assert!(!by_name("required").has_default);
    let json = serde_json::to_string(&parsed.traits).unwrap();
    assert_eq!(json.matches("has_default").count(), 1);
}

// PVIZ-207 (PASS-75): path-call value sites become `producer_chain`
// hints; trait default methods emit hints (never through `Self`); a
// locally bound callee stays unknown.
#[test]
fn producer_chain_and_trait_default_hints() {
    let parsed = parse_fixture(
        r#"
        pub struct Store;
        impl Store { pub fn new() -> Self { Store {} } pub fn again() -> Self { Self::new() } }
        pub fn make() -> Store { Store::new() }
        pub fn mixed(c: bool) -> Store { if c { Store {} } else { make() } }
        pub fn closure_bound() -> Store { let f = make; f() }
        pub fn nested() -> Store { fn inner() -> Store { Store {} } inner() }
        pub trait Factory {
            fn build(&self) -> Store { make() }
            fn me(&self) -> Self where Self: Sized { Self::default_me() }
            fn default_me() -> Self where Self: Sized;
            fn lit(&self) -> Store { Store {} }
        }
        "#,
    );
    let by_name = |n: &str| parsed.producer_hints.iter().find(|h| h.func_name == n);
    assert_eq!(by_name("new").unwrap().evidence_kind, "direct_return");
    let again = by_name("again").unwrap();
    assert_eq!(again.evidence_kind, "producer_chain");
    assert_eq!(again.value_sites[0].callee_path.as_deref(), Some("Self::new"));
    assert_eq!(by_name("make").unwrap().value_sites[0].callee_path.as_deref(), Some("Store::new"));
    let mixed = by_name("mixed").unwrap();
    assert_eq!(mixed.type_simple, "");
    assert_eq!(mixed.value_sites.len(), 2);
    assert!(by_name("closure_bound").is_none());
    let nested = by_name("nested").unwrap();
    assert_eq!(nested.value_sites[0].callee_path.as_deref(), Some("inner"));
    let inner = by_name("inner").unwrap();
    assert_eq!(inner.caller_scope.as_deref(), Some("nested"));
    let build = by_name("build").unwrap();
    assert!(build.trait_default);
    assert_eq!(build.caller_owner.as_deref(), Some("Factory"));
    assert!(by_name("me").is_none());
    assert_eq!(by_name("lit").unwrap().evidence_kind, "direct_return");
    let hj = serde_json::to_string(&parsed.producer_hints).unwrap();
    assert_eq!(hj.matches("trait_default").count(), 2);
}

// PVIZ-125 (PASS-53): a Cargo.toml above the scan root is never consulted.
#[test]
fn cargo_search_stops_at_scan_root() {
    let base = std::env::temp_dir().join(format!("p53_cargo_ceiling_{}", std::process::id()));
    let root = base.join("scan");
    let sub = root.join("tools").join("x");
    std::fs::create_dir_all(&sub).unwrap();
    std::fs::write(base.join("Cargo.toml"), "[package]\nname = \"outside\"\n").unwrap();
    assert!(find_nearest_cargo_toml_within(&sub, Some(root.as_path())).is_none());
    assert!(find_nearest_cargo_toml_within(&sub, None).is_some());
    std::fs::write(root.join("Cargo.toml"), "[package]\nname = \"inside\"\n").unwrap();
    assert_eq!(
        find_nearest_cargo_toml_within(&sub, Some(root.as_path())),
        Some(root.join("Cargo.toml"))
    );
    let _ = std::fs::remove_dir_all(&base);
}

// PVIZ-072 (PASS-35): structural module path fixtures.
fn mp(rel: &str) -> String {
    let segs: Vec<&str> = rel.split('/').filter(|s| !s.is_empty()).collect();
    module_path_from_segments("c", &segs)
}

#[test]
fn module_path_crate_roots_are_exact_filenames() {
    assert_eq!(mp("src/lib.rs"), "c");
    assert_eq!(mp("src/main.rs"), "c");
    assert_eq!(mp("src/domain.rs"), "c::domain");
    assert_eq!(mp("src/shoplib.rs"), "c::shoplib");
    assert_eq!(mp("src/xmain.rs"), "c::xmain");
}

#[test]
fn module_path_mod_rs_is_exact_segment() {
    assert_eq!(mp("src/store/mod.rs"), "c::store");
    assert_eq!(mp("src/storemod.rs"), "c::storemod");
    assert_eq!(mp("src/a/storemod.rs"), "c::a::storemod");
    assert_eq!(mp("src/mod.rs"), "c");
}

#[test]
fn module_path_foo_foobar_and_parents_stay_distinct() {
    assert_eq!(mp("src/foo.rs"), "c::foo");
    assert_eq!(mp("src/foobar.rs"), "c::foobar");
    assert_eq!(mp("src/a/foo.rs"), "c::a::foo");
    assert_eq!(mp("src/b/foo.rs"), "c::b::foo");
    assert_eq!(mp("src/a/b/c.rs"), "c::a::b::c");
    assert_eq!(mp("src/a/b/mod.rs"), "c::a::b");
    assert_eq!(mp("src/a/main.rs"), "c::a::main");
    assert_eq!(mp("src/a/lib.rs"), "c::a::lib");
}

#[test]
fn module_path_src_root_is_exact_segment() {
    assert_eq!(mp("crates/x/src/foo.rs"), "c::foo");
    assert_eq!(mp("mysrc/foo.rs"), "c::mysrc::foo");
    assert_eq!(mp("srcx/lib.rs"), "c::srcx::lib");
    assert_eq!(mp("lib.rs"), "c");
}

#[test]
fn impl_and_trait_record_lexical_scope() {
    let parsed = parse_fixture(
        r#"
        trait Top { fn t(&self); }
        mod a {
            pub trait Shape { fn area(&self); }
            impl Shape for super::S { fn area(&self) {} }
        }
        impl Top for S { fn t(&self) {} }
        impl S { fn own(&self) {} }
        "#,
    );
    let traits: Vec<(&str, Vec<String>)> = parsed
        .traits
        .iter()
        .map(|t| (t.name.as_str(), t.lexical_module_path.clone()))
        .collect();
    assert!(traits.contains(&("Top", vec![])));
    assert!(traits.contains(&("Shape", vec!["a".to_string()])));
    let impls: Vec<(Option<String>, Vec<String>)> = parsed
        .impls
        .iter()
        .map(|i| (i.trait_name.clone(), i.lexical_module_path.clone()))
        .collect();
    assert!(impls.contains(&(Some("Shape".to_string()), vec!["a".to_string()])));
    assert!(impls.contains(&(Some("Top".to_string()), vec![])));
    assert!(impls.contains(&(None, vec![])));
}

#[test]
fn records_known_empty_scope_for_file_level_imports() {
    let parsed = parse_fixture("use crate::config::Settings;");
    assert_eq!(parsed.use_statements.len(), 1);

    let use_stmt = &parsed.use_statements[0];
    assert_eq!(use_stmt.path, "crate::config::Settings");
    assert!(use_stmt.lexical_scope_known);
    assert!(use_stmt.lexical_module_path.is_empty());
}

#[test]
fn preserves_module_scope_for_function_local_imports() {
    let parsed = parse_fixture(
        r#"
        mod outer {
            mod inner {
                fn run() {
                    use super::Helper;
                }
            }
        }
        "#,
    );

    let use_stmt = parsed
        .use_statements
        .iter()
        .find(|use_stmt| use_stmt.path == "super::Helper")
        .expect("function-local use should be captured");

    assert_eq!(
        use_stmt.lexical_module_path,
        vec!["outer".to_string(), "inner".to_string()]
    );
    assert!(use_stmt.lexical_scope_known);
}
