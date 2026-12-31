// SPDX-License-Identifier: AGPL-3.0-only
// backend/pviz_engine/tools/ts_oracle/oracle.js
//
// Accuracy overhaul (2026-12-11): the TypeScript type-checker oracle. Builds ONE TypeScript program over the analyzed
// repository's TS/JS files with our own pinned compiler (never the repository's) and, for every call expression whose
// signature the checker resolves to a declaration, writes where that declaration is. Nothing of the repository is run:
// its sources are read and type-checked only (noEmit), its tsconfig `plugins` are ignored.
//
//   node oracle.js INPUT.json OUTPUT.json
//   INPUT  {"root": "/abs/repo", "files": ["rel/a.ts", ..]}
//   OUTPUT {"typescript": "6.0.3", "files": n, "calls": [[file, line, col, callee, kind, origin, declFile, qual, declLine], ..]}
//     origin: "repo" | "lib" (TypeScript's lib.*.d.ts) | "package" (node_modules or another .d.ts outside the repository)
//     qual:   the declaration's engine-style name -- `f`, `Outer.inner`, `C.m`, `C.<static>.m` ("" when it has none)
"use strict";
const fs = require("fs");
const path = require("path");
const ts = require(process.env.PVIZ_TS_LIB || "/opt/pviz-ref/ts-oracle/typescript/lib/typescript.js");

const [, , inPath, outPath] = process.argv;
const input = JSON.parse(fs.readFileSync(inPath, "utf8"));
const root = path.resolve(input.root);
const abs = input.files.map((f) => path.join(root, f));

// the repository's root tsconfig: only module resolution and JSX settings are taken from it
let base = {};
const cfgPath = path.join(root, "tsconfig.json");
if (fs.existsSync(cfgPath)) {
  const read = ts.readConfigFile(cfgPath, ts.sys.readFile);
  if (!read.error && read.config) {
    const parsed = ts.parseJsonConfigFileContent(read.config, ts.sys, root);
    const o = parsed.options || {};
    for (const k of ["baseUrl", "paths", "jsx", "jsxFactory", "jsxImportSource", "moduleResolution", "module", "target",
                     "experimentalDecorators", "esModuleInterop", "allowSyntheticDefaultImports", "resolveJsonModule"]) {
      if (o[k] !== undefined) base[k] = o[k];
    }
  }
}
const options = Object.assign({
  target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler,
  jsx: ts.JsxEmit.Preserve, esModuleInterop: true, allowSyntheticDefaultImports: true, resolveJsonModule: true,
  experimentalDecorators: true,
}, base, { allowJs: true, checkJs: false, noEmit: true, skipLibCheck: true, plugins: undefined, types: undefined });

const program = ts.createProgram(abs, options);
const checker = program.getTypeChecker();
const libDir = path.dirname(require.resolve(process.env.PVIZ_TS_LIB || "/opt/pviz-ref/ts-oracle/typescript/lib/typescript.js"));

function origin(fileName) {
  const f = path.resolve(fileName);
  if (f.startsWith(libDir + path.sep)) return "lib";
  if (f.split(path.sep).includes("node_modules")) return "package";
  if (f.startsWith(root + path.sep)) return "repo";
  return "package";
}

function nameOf(node) {
  if (!node || !node.name) return "";
  if (ts.isIdentifier(node.name) || ts.isPrivateIdentifier(node.name) || ts.isStringLiteral(node.name)) return node.name.text;
  return "";
}

// `Outer.inner`, `C.m`, `C.<static>.m`: the enclosing named functions / classes / variable-held functions, outermost first
function qualName(decl) {
  const parts = [];
  let n = decl;
  let isStatic = false;
  if (ts.isMethodDeclaration(decl) || ts.isPropertyDeclaration(decl) || ts.isGetAccessor(decl) || ts.isSetAccessor(decl)) {
    isStatic = !!(ts.getCombinedModifierFlags(decl) & ts.ModifierFlags.Static);
  }
  while (n && !ts.isSourceFile(n)) {
    let nm = "";
    if (ts.isFunctionDeclaration(n) || ts.isClassDeclaration(n) || ts.isMethodDeclaration(n) || ts.isPropertyDeclaration(n)
        || ts.isGetAccessor(n) || ts.isSetAccessor(n) || ts.isModuleDeclaration(n)) {
      nm = nameOf(n);
    } else if (ts.isVariableDeclaration(n) && ts.isIdentifier(n.name)) {
      nm = n.name.text;
    } else if (ts.isConstructorDeclaration(n)) {
      nm = "constructor";
    }
    if (nm) parts.unshift(nm);
    n = n.parent;
  }
  if (isStatic && parts.length >= 2) parts.splice(parts.length - 1, 0, "<static>");
  return parts.join(".");
}

// the node that names the callee (`f`, the `m` of `x.m`, the "m" of x["m"]), or undefined
function calleeNode(expr) {
  if (!expr) return undefined;
  if (ts.isIdentifier(expr)) return expr;
  if (ts.isPropertyAccessExpression(expr)) return expr.name;
  if (ts.isElementAccessExpression(expr) && ts.isStringLiteral(expr.argumentExpression)) return expr.argumentExpression;
  return undefined;
}

const out = [];
for (const sf of program.getSourceFiles()) {
  if (origin(sf.fileName) !== "repo") continue;
  const rel = path.relative(root, sf.fileName).split(path.sep).join("/");
  const visit = (node) => {
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      const cn = calleeNode(node.expression);
      const callee = cn ? (cn.text || "") : "";
      let sig;
      try { sig = checker.getResolvedSignature(node); } catch (e) { sig = undefined; }
      const decl = sig && sig.declaration;
      if (callee && decl && !ts.isJSDocSignature(decl)) {
        const dsf = decl.getSourceFile();
        const at = sf.getLineAndCharacterOfPosition(cn.getStart(sf));
        const dl = dsf.getLineAndCharacterOfPosition(decl.getStart(dsf));
        const o = origin(dsf.fileName);
        out.push([rel, at.line + 1, at.character + 1, callee, ts.SyntaxKind[decl.kind], o,
                  o === "repo" ? path.relative(root, dsf.fileName).split(path.sep).join("/") : "",
                  o === "repo" ? qualName(decl) : "", dl.line + 1]);
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
}
fs.writeFileSync(outPath, JSON.stringify({ typescript: ts.version, files: abs.length, calls: out }));
