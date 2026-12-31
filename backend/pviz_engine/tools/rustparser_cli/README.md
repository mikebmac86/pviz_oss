# rustparser_cli

Rust parser CLI tool using the `syn` crate for accurate Rust code analysis.

## Build

```bash
# Build release binary
cargo build --release

# Binary will be at: target/release/rustparser_cli
```

First build takes 2-3 minutes (downloads dependencies). Subsequent builds take 10-20 seconds.

## Usage

```bash
./target/release/rustparser_cli <file.rs>
```

Outputs JSON with parsed symbols:
- use statements
- mod declarations  
- functions (with async/unsafe/pub markers)
- structs (with derives and fields)
- enums (with derives and variants)
- traits (with supertraits and methods)
- impl blocks
- type aliases
- attributes

## Output Format

```json
{
  "ok": true,
  "parse_status": "ok",
  "error": null,
  "problems": [],
  "module_path": null,
  "use_statements": [...],
  "functions": [...],
  "structs": [...],
  "enums": [...],
  "traits": [...],
  "impls": [...],
  "type_aliases": [...],
  "attributes": [...],
  "is_lib": false,
  "is_main": true,
  "is_mod": false,
  "loc_code": 42
}
```