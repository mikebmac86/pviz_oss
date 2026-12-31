// SPDX-License-Identifier: AGPL-3.0-only
//! Crate name and module path of a source file, from its Cargo.toml and location.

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


// ---------------------------
// Module path heuristics
// ---------------------------

pub(crate) fn read_cargo_package_name(cargo_toml: &Path) -> Option<String> {
    // Lightweight: scan for:
    // [package]
    // name = "foo"
    let s = fs::read_to_string(cargo_toml).ok()?;
    let mut in_pkg = false;
    for line in s.lines() {
        let l = line.trim();
        if l.starts_with('[') && l.ends_with(']') {
            in_pkg = l == "[package]";
            continue;
        }
        if !in_pkg {
            continue;
        }
        if let Some(rest) = l.strip_prefix("name") {
            let rest = rest.trim_start();
            if let Some(rest) = rest.strip_prefix('=') {
                let v = rest.trim();
                // allow quotes
                let v = v.trim_matches('"').trim_matches('\'').trim();
                if !v.is_empty() {
                    return Some(v.to_string());
                }
            }
        }
    }
    None
}

/// PVIZ-125 (PASS-53): nearest Cargo.toml at or above `dir`, never above
/// `ceiling` (the scan root) when `dir` lies inside it, so a manifest that
/// happens to sit above the scanned tree cannot name its crates.
pub(crate) fn find_nearest_cargo_toml_within(dir: &Path, ceiling: Option<&Path>) -> Option<PathBuf> {
    let ceiling = ceiling.filter(|c| dir.starts_with(c));
    let mut dir = dir;
    loop {
        let cand = dir.join("Cargo.toml");
        if cand.exists() {
            return Some(cand);
        }
        if Some(dir) == ceiling {
            return None;
        }
        dir = dir.parent()?;
    }
}

pub(crate) fn module_path_from_file(path: &Path) -> Option<String> {
    // Module identity must not depend on where the corpus is checked out
    // (PVIZ-125): segments are taken relative to the scan root, from env
    // (PVIZ_REPO_ROOT or RUSTPARSER_REPO_ROOT; the analyzer always sets
    // PVIZ_REPO_ROOT), otherwise current_dir. A file outside that root keeps
    // the pre-existing whole-path behavior.
    let repo_root = env::var("PVIZ_REPO_ROOT")
        .ok()
        .or_else(|| env::var("RUSTPARSER_REPO_ROOT").ok())
        .filter(|s| !s.trim().is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));

    let abs = path;
    let rel = abs.strip_prefix(&repo_root).unwrap_or(abs);

    let rel_s = rel.to_string_lossy().replace('\\', "/");

    // Find crate name best-effort from nearest Cargo.toml inside the scan root
    let crate_name = abs
        .parent()
        .and_then(|d| find_nearest_cargo_toml_within(d, Some(repo_root.as_path())))
        .and_then(|ct| read_cargo_package_name(&ct))
        .unwrap_or_else(|| "crate".to_string());

    let segments: Vec<&str> = rel_s
        .split('/')
        .filter(|seg| !seg.is_empty() && *seg != ".")
        .collect();
    Some(module_path_from_segments(&crate_name, &segments))
}

/// PVIZ-072 (PASS-35): structural module path from repo-relative path
/// segments. Every comparison is whole-segment equality -- never a string
/// prefix/suffix test -- so `domain.rs` is not `main.rs`, `shoplib.rs` is
/// not `lib.rs`, `storemod.rs` is not `mod.rs`, and `mysrc/` is not `src/`.
///
/// - src/lib.rs, src/main.rs        => crate
/// - src/foo.rs, src/foo/mod.rs     => crate::foo
/// - src/foo/bar.rs                 => crate::foo::bar
/// - src/foo/main.rs                => crate::foo::main (only a file directly
///   under the source root is a crate root, matching rust_canonical's
///   derive_module_from_path)
///
/// The source root is the first directory segment exactly equal to `src`;
/// without one, the whole relative path is used (pre-existing behavior).
pub(crate) fn module_path_from_segments(crate_name: &str, segments: &[&str]) -> String {
    let rest: &[&str] = match segments
        .iter()
        .take(segments.len().saturating_sub(1))
        .position(|seg| *seg == "src")
    {
        Some(idx) => &segments[idx + 1..],
        None => segments,
    };

    let (leaf, dirs) = match rest.split_last() {
        Some((leaf, dirs)) => (*leaf, dirs),
        None => return crate_name.to_string(),
    };

    if dirs.is_empty() && (leaf == "lib.rs" || leaf == "main.rs") {
        return crate_name.to_string();
    }

    let mut modules: Vec<&str> = dirs.to_vec();
    if leaf != "mod.rs" {
        match leaf.strip_suffix(".rs") {
            Some(stem) if !stem.is_empty() => modules.push(stem),
            Some(_) => {}
            None => modules.push(leaf),
        }
    }

    if modules.is_empty() {
        return crate_name.to_string();
    }
    format!("{}::{}", crate_name, modules.join("::"))
}
