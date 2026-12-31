// SPDX-License-Identifier: AGPL-3.0-only
mod model;
mod parse;
mod paths;
mod producer_flow;
mod receiver;
mod spans;
mod visitor;
#[path = "visitor/visit_impl.rs"]
mod visit_impl;

#[cfg(test)]
mod tests;

use std::env;
use std::path::PathBuf;

use crate::parse::parse_file;

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        eprintln!("Usage: rustparser_cli <file.rs>");
        std::process::exit(1);
    }

    let file_path = PathBuf::from(&args[1]);
    let result = parse_file(file_path);

    match serde_json::to_string_pretty(&result) {
        Ok(json) => println!("{}", json),
        Err(e) => {
            eprintln!("JSON serialization error: {}", e);
            std::process::exit(1);
        }
    }
}
