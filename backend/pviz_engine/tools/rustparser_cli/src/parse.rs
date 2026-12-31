// SPDX-License-Identifier: AGPL-3.0-only
//! Parse one source file into its ParsedFile record.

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
#[allow(unused_imports)]
use crate::visitor::FileVisitor;

pub(crate) fn parse_file(path: PathBuf) -> ParsedFile {
    let filename = path.file_name().and_then(|s| s.to_str()).unwrap_or("");

    let content = match fs::read_to_string(&path) {
        Ok(c) => c,
        Err(e) => {
            return ParsedFile {
                ok: false,
                parse_status: "read_error".to_string(),
                error: Some(e.to_string()),
                problems: vec![format!("Failed to read file: {}", e)],
                module_path: module_path_from_file(&path),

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
                loc_code: 0,
            };
        }
    };

    let loc_code = content.lines().count() as i32;
    let module_path = module_path_from_file(&path);

    match syn::parse_file(&content) {
        Ok(syntax_tree) => {
            let mut visitor = FileVisitor::new(filename, loc_code, module_path);
            visitor.visit_file(&syntax_tree);
            visitor.result
        }
        Err(e) => ParsedFile {
            ok: false,
            parse_status: "parse_error".to_string(),
            error: Some(e.to_string()),
            problems: vec![format!("Parse error: {}", e)],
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
    }
}
