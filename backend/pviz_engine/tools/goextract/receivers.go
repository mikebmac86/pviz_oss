// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/receivers.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"strconv"
)

// packageVarRef returns (qualifier, name) when expr denotes a package-level
// variable syntactically: a bare identifier not declared anywhere in the
// function and not an import/top-level func/type/const name, or `q.Name`
// with q such an import qualifier. The resolver decides whether that
// variable exists and has a static named type.
func packageVarRef(expr ast.Expr, env map[string]goBinding, ctx *goWalkCtx) (string, string, bool) {
	switch x := expr.(type) {
	case *ast.Ident:
		n := x.Name
		if n == "" || n == "_" || ctx.isLocal(n) || ctx.importNames[n] || ctx.pkgNames[n] {
			return "", "", false
		}
		if _, bound := env[n]; bound {
			return "", "", false
		}
		if n == "nil" || n == "true" || n == "false" || n == "iota" {
			return "", "", false
		}
		return "", n, true
	case *ast.SelectorExpr:
		id, isIdent := x.X.(*ast.Ident)
		if !isIdent || x.Sel == nil || x.Sel.Name == "" || !ctx.importNames[id.Name] || ctx.isLocal(id.Name) {
			return "", "", false
		}
		if _, bound := env[id.Name]; bound {
			return "", "", false
		}
		return id.Name, x.Sel.Name, true
	}
	return "", "", false
}

// emitOneReceiverCall emits a ReceiverBindRef for one call expression of the
// form `q.M(...)` whose base identifier q is bound in env -- or (PVIZ-234,
// PASS-91) whose receiver is any other expression (`s.f.M()`, `xs[i].M()`,
// `F().M()`, `x.(T).M()`, `T{}.M()`, `pkg.V.M()`) with a binding
// established by bindingFromValue in env's static view (an escaped name is
// seen only through its static type). Qualifier is then the expression
// text, as in the matching CallRef (ReceiverExpr).
func emitOneReceiverCall(call *ast.CallExpr, env map[string]goBinding, ctx *goWalkCtx) {
	// FW-08 (pass F02): a method VALUE passed as an argument (`r.GET("/",
	// h.List)`, `reg("/", h.List)`) gets the same binding evidence, marked
	// MethodValue and keyed by the argument's own line (GoArgRef.Line).
	for _, arg := range call.Args {
		if as, ok := unparen(arg).(*ast.SelectorExpr); ok && as.Sel != nil && as.Sel.Name != "" {
			emitReceiverRef(as, arg.Pos(), true, env, ctx)
		}
	}
	if id, isID := unparen(call.Fun).(*ast.Ident); isID {
		emitFuncValueRef(id, call.Pos(), env, ctx)
		return
	}
	sel, isSel := call.Fun.(*ast.SelectorExpr)
	if !isSel || sel.Sel == nil || sel.Sel.Name == "" {
		return
	}
	emitReceiverRef(sel, call.Pos(), false, env, ctx)
}

// emitFuncValueRef (accuracy overhaul, Go): a bare call `f(..)` of a local
// whose value is, at that point, the result of one call -- `ctx, cancel :=
// context.WithCancel(..)` then `cancel()` -- gets a ReceiverBindRef with
// Qualifier f and an empty Method, so the resolver can tell whose code
// produced the function value. Nothing for a typed declaration alone.
func emitFuncValueRef(id *ast.Ident, pos token.Pos, env map[string]goBinding, ctx *goWalkCtx) {
	if id.Name == "" || ctx.escaped[id.Name] {
		return
	}
	b, bound := env[id.Name]
	if !bound || b.isRecv || b.isTypeName() || (b.kind != "producer" && b.kind != "derived") {
		return
	}
	ln, _ := posLineCol(ctx.fset, pos)
	ref := ReceiverBindRef{
		CallerName: ctx.callerName, CallerRecv: ctx.callerRecv, Closure: ctx.closure, Line: ln,
		Qualifier: id.Name,
	}
	if b.kind == "derived" {
		ref.BindKind = "static_chain"
		if ref.Chain = chainRefOf(b.chain); ref.Chain == nil {
			return
		}
	} else {
		ref.BindKind = "producer"
		ref.ProducerQualifier = b.qualifier
		ref.ProducerFunc = b.funcName
		if b.resultCount >= 2 {
			ref.ProducerResultIndex = b.resultIndex
			ref.ProducerResultCount = b.resultCount
		}
	}
	*ctx.out = append(*ctx.out, ref)
}

// emitReceiverRef is emitOneReceiverCall's body for one selector `q.M` at
// pos (a call's callee, or -- methodValue -- a method-value argument).
func emitReceiverRef(sel *ast.SelectorExpr, pos token.Pos, methodValue bool, env map[string]goBinding, ctx *goWalkCtx) {
	var binding goBinding
	qualifier := ""
	id, isIdent := unparen(sel.X).(*ast.Ident)
	if !isIdent {
		b, ok := bindingFromValue(sel.X, staticEnvView(env, ctx), ctx)
		if !ok || b.kind == "pkgvar" && !b.varIsStatic {
			return
		}
		binding, qualifier = b, receiverExprText(sel.X)
	} else {
		if id.Name == "" {
			return
		}
		b, bound := env[id.Name]
		if !bound {
			// PVIZ-200: `pkgVar.M()` directly on a package-level variable.
			q, n, isVar := packageVarRef(id, env, ctx)
			if !isVar {
				return
			}
			b = goBinding{kind: "pkgvar", varQualifier: q, varName: n, varIsStatic: true}
		}
		binding, qualifier = b, id.Name
		if binding.kind == "container" || binding.isRecv || binding.isTypeName() {
			return
		}
		if ctx.escaped[id.Name] {
			var ok bool
			if binding, ok = binding.staticOnly(); !ok {
				return
			}
		}
	}
	if binding.kind == "container" || binding.isTypeName() {
		return
	}
	ln, _ := posLineCol(ctx.fset, pos)
	ref := ReceiverBindRef{
		CallerName: ctx.callerName,
		CallerRecv: ctx.callerRecv,
		Closure:    ctx.closure,
		Line:       ln,
		Qualifier:  qualifier,
		Method:     sel.Sel.Name,
		MethodValue: methodValue,
	}
	if binding.kind == "derived" {
		// PVIZ-217: the receiver's static type is the chain itself.
		ref.BindKind = "static_chain"
		if ref.Chain = chainRefOf(binding.chain); ref.Chain == nil {
			return
		}
		*ctx.out = append(*ctx.out, ref)
		return
	}
	if !binding.hasStatic && binding.chain != "" &&
		!(binding.kind == "producer" && binding.chain == baseChain("result", binding.qualifier, binding.funcName, binding.resultIndex, binding.resultCount)) {
		// PVIZ-217: the variable's own symbolic static type (fallback).
		ref.Chain = chainRefOf(binding.chain)
	}
	if binding.kind == "typed" {
		ref.BindKind = "typed_local"
		ref.DeclQualifier = binding.declQualifier
		ref.DeclTypeSimple = binding.declTypeSimple
	} else if binding.kind == "pkgvar" {
		ref.BindKind = "package_var"
		ref.VarQualifier = binding.varQualifier
		ref.VarName = binding.varName
	} else {
		ref.BindKind = "producer"
		ref.ProducerQualifier = binding.qualifier
		ref.ProducerFunc = binding.funcName
		if binding.resultCount >= 2 {
			ref.ProducerResultIndex = binding.resultIndex
			ref.ProducerResultCount = binding.resultCount
		}
		// PVIZ-103: the static declared type travels with the producer
		// binding; Python falls back to it only if the producer is unproven.
		if binding.hasStatic {
			ref.DeclQualifier = binding.staticQualifier
			ref.DeclTypeSimple = binding.staticTypeSimple
		}
	}
	*ctx.out = append(*ctx.out, ref)
}

// emitReceiverCallsIn emits every bound receiver call anywhere inside one
// expression (PVIZ-127, PASS-44): operands, call arguments, composite
// literal values, index expressions, conversions, conditions -- not only a
// top-level call. All calls of one expression are evaluated against the
// same environment: Go expressions cannot rebind a local variable. A
// function literal body runs at an unknown later time: it is walked as its
// own closure scope (walkClosure, PVIZ-155), never against env itself.
func emitReceiverCallsIn(expr ast.Node, env map[string]goBinding, ctx *goWalkCtx) {
	if expr == nil {
		return
	}
	ast.Inspect(expr, func(n ast.Node) bool {
		switch x := n.(type) {
		case *ast.FuncLit:
			walkClosure(x, env, ctx)
			return false
		case *ast.CallExpr:
			emitOneReceiverCall(x, env, ctx)
		case *ast.CompositeLit:
			// Open defect Go 5: a method VALUE in a field of a struct of an imported package
			// (`&cobra.Command{Run: status.Print}`, `fx.Hook{OnStop: srv.stop}`) gets the same binding
			// evidence as a method-value argument, keyed by the value's own line. Only literals whose type
			// is written `pkg.Type`: that is where a library takes a callback; a struct of the package
			// itself copying fields (`T{Port: cfg.Port}`) is left alone.
			if ts, ok := x.Type.(*ast.SelectorExpr); ok {
				if pk, isPkg := ts.X.(*ast.Ident); isPkg && ctx.importNames[pk.Name] && !ctx.isLocal(pk.Name) {
					for _, elt := range x.Elts {
						kv, isKV := elt.(*ast.KeyValueExpr)
						if !isKV {
							continue
						}
						if vs, isSel := unparen(kv.Value).(*ast.SelectorExpr); isSel && vs.Sel != nil && vs.Sel.Name != "" {
							emitReceiverRef(vs, kv.Value.Pos(), true, env, ctx)
						}
					}
				}
			}
		}
		return true
	})
}

// walkClosure walks one function literal body in its own scope (PVIZ-155,
// PASS-58), attributed to the literal's synthetic closure identity. The
// environment is restricted to (a) the STATIC declared type of every
// captured name visible at the literal (never a dynamic binding: the body
// runs at an unknown time, after any later rebinding), and (b) the
// literal's own typed parameters; its own locals then bind by the ordinary
// rules. A captured name stays static-only for the whole body even where
// the closure assigns it, as does a name assigned in a nested literal or
// whose address is taken. Nothing flows back into env.
func walkClosure(lit *ast.FuncLit, env map[string]goBinding, ctx *goWalkCtx) {
	path, known := ctx.paths[lit]
	if lit.Body == nil || !known {
		return
	}
	cenv := map[string]goBinding{}
	escaped := map[string]bool{}
	for name, b := range env {
		if funcTypeDeclares(lit.Type, name) {
			continue // shadowed by the literal's own parameter/result
		}
		escaped[name] = true
		if sb, ok := b.staticOnly(); ok {
			cenv[name] = sb
		}
	}
	// A name the body assigns but never declares itself is captured (or
	// package-level) even when env has no binding for it.
	own := ownDeclaredNamesIn(lit.Body)
	for name := range assignedNamesIn(lit.Body) {
		if !own[name] && !funcTypeDeclares(lit.Type, name) {
			escaped[name] = true
		}
	}
	ast.Inspect(lit.Body, func(n ast.Node) bool {
		if inner, ok := n.(*ast.FuncLit); ok && inner.Body != nil {
			for k := range assignedNamesIn(inner.Body) {
				escaped[k] = true
			}
		}
		return true
	})
	for k := range addressTakenIn(lit.Body) {
		escaped[k] = true
	}
	seedParamBindings(cenv, lit.Type)
	locals := map[string]bool{}
	for k := range ctx.locals {
		locals[k] = true
	}
	for k := range funcLocals(nil, lit.Type, lit.Body) {
		locals[k] = true
	}
	cctx := &goWalkCtx{
		fset: ctx.fset, callerName: ctx.callerName, callerRecv: ctx.callerRecv,
		closure: path, paths: ctx.paths, escaped: escaped, out: ctx.out,
		locals: locals, importNames: ctx.importNames, pkgNames: ctx.pkgNames,
		localIDs: ctx.localIDs,
	}
	walkGoBinds(lit.Body.List, cenv, cctx)
}

// ownDeclaredNamesIn returns every name a function body declares at any
// block depth (`:=`, `var`, `range` with `:=`), not descending into nested
// function literals (their declarations are their own).
func ownDeclaredNamesIn(body *ast.BlockStmt) map[string]bool {
	out := map[string]bool{}
	add := func(e ast.Expr) {
		if name := identName(e); name != "" {
			out[name] = true
		}
	}
	ast.Inspect(body, func(n ast.Node) bool {
		switch s := n.(type) {
		case *ast.FuncLit:
			return false
		case *ast.AssignStmt:
			if s.Tok == token.DEFINE {
				for _, lhs := range s.Lhs {
					add(lhs)
				}
			}
		case *ast.ValueSpec:
			for _, nm := range s.Names {
				add(nm)
			}
		case *ast.TypeSpec:
			add(s.Name) // PVIZ-234: a local type is a local name
		case *ast.RangeStmt:
			if s.Tok == token.DEFINE {
				add(s.Key)
				add(s.Value)
			}
		}
		return true
	})
	return out
}

// funcLocals returns every name a function declares: receiver, parameters,
// results and (ownDeclaredNamesIn) body declarations at any block depth.
func funcLocals(recv *ast.FieldList, ft *ast.FuncType, body *ast.BlockStmt) map[string]bool {
	out := map[string]bool{}
	for _, fl := range []*ast.FieldList{recv, ftParams(ft), ftResults(ft)} {
		if fl == nil {
			continue
		}
		for _, f := range fl.List {
			for _, nm := range f.Names {
				if nm != nil && nm.Name != "" && nm.Name != "_" {
					out[nm.Name] = true
				}
			}
		}
	}
	if body != nil {
		for k := range ownDeclaredNamesIn(body) {
			out[k] = true
		}
	}
	return out
}

func ftParams(ft *ast.FuncType) *ast.FieldList {
	if ft == nil {
		return nil
	}
	return ft.Params
}

func ftResults(ft *ast.FuncType) *ast.FieldList {
	if ft == nil {
		return nil
	}
	return ft.Results
}

// fileImportNames is the set of import qualifiers of a file (alias, else
// the conventional default name; blank/dot imports bind none).
func fileImportNames(file *ast.File) map[string]bool {
	out := map[string]bool{}
	for _, is := range file.Imports {
		path, err := strconv.Unquote(is.Path.Value)
		if err != nil || path == "" {
			continue
		}
		q := defaultImportName(path)
		if is.Name != nil {
			q = is.Name.Name
		}
		if q != "" && q != "_" && q != "." {
			out[q] = true
		}
	}
	return out
}

// fileNonVarNames is the set of the file's top-level function, type and
// constant names (never a package-level variable).
func fileNonVarNames(file *ast.File) map[string]bool {
	out := map[string]bool{}
	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			if d.Recv == nil && d.Name != nil {
				out[d.Name.Name] = true
			}
		case *ast.GenDecl:
			for _, spec := range d.Specs {
				switch sp := spec.(type) {
				case *ast.TypeSpec:
					if sp.Name != nil {
						out[sp.Name.Name] = true
					}
				case *ast.ValueSpec:
					if d.Tok == token.CONST {
						for _, nm := range sp.Names {
							out[nm.Name] = true
						}
					}
				}
			}
		}
	}
	return out
}

// paramContainerOf is containerTypeOf for a parameter type, where a
// variadic `...T` is a `[]T`.
func paramContainerOf(expr ast.Expr, env map[string]goBinding) (goBinding, bool) {
	if el, isEllipsis := expr.(*ast.Ellipsis); isEllipsis {
		return containerTypeOf(&ast.ArrayType{Elt: el.Elt}, env)
	}
	return containerTypeOf(expr, env)
}

// rangeVarBinding is the static binding of a `for k, v := range x`
// variable (isKey: the first one) when x is a known container variable or
// a container literal/make; ok=false otherwise (including the int index
// of a slice/array and every string/integer/function range).
func rangeVarBinding(s *ast.RangeStmt, isKey bool, env map[string]goBinding, ctx *goWalkCtx) (goBinding, bool) {
	x := unparen(s.X)
	var c goBinding
	found := false
	if id, isIdent := x.(*ast.Ident); isIdent {
		if b, bound := env[id.Name]; bound && b.kind == "container" {
			c, found = b, true
		}
	} else if cb, ok := containerValueOf(x, env, ctx); ok {
		c, found = cb, true
	}
	if !found {
		// PVIZ-217: range over a struct field, a method result, ... -- the
		// key/value type follows from that expression's static type.
		step := "rv"
		if isKey {
			step = "rk"
		}
		if cc := chainStep(staticChainOfExpr(x, env, ctx, 0), step); cc != "" {
			return goBinding{kind: "derived", chain: cc}, true
		}
		return goBinding{}, false
	}
	switch c.container {
	case "chan":
		if !isKey {
			return goBinding{}, false
		}
		return elemBinding(c, true)
	case "map":
		return elemBinding(c, isKey)
	}
	if isKey {
		return goBinding{}, false
	}
	return elemBinding(c, false)
}

// addressTakenIn returns every identifier whose address is taken (`&name`)
// anywhere inside node, including nested function literals.
func addressTakenIn(node ast.Node) map[string]bool {
	out := map[string]bool{}
	ast.Inspect(node, func(n ast.Node) bool {
		if u, ok := n.(*ast.UnaryExpr); ok && u.Op == token.AND {
			if name := identName(u.X); name != "" {
				out[name] = true
			}
		}
		return true
	})
	return out
}

// seedParamBindings binds each parameter with an exact declared type
// (PVIZ-042) as a typed binding of that static type. PVIZ-234 (PASS-91):
// parameter types are read in the scope enclosing the signature (env: type
// parameters, captured local types) -- a type parameter `x T` is never
// typed, a local type `x L` is its local-type chain, a func type `fn
// func() *T` its signature.
func seedParamBindings(env map[string]goBinding, ft *ast.FuncType) {
	if ft == nil || ft.Params == nil {
		return
	}
	type seeded struct {
		name string
		b    goBinding
		ok   bool
	}
	var out []seeded
	for _, field := range ft.Params.List {
		b, ok := typeBindingOf(field.Type, env)
		if !ok {
			b, ok = paramContainerOf(field.Type, env) // PVIZ-200: `xs []*T`, `m map[K]V`, `xs ...T`
		}
		if !ok {
			b, ok = funcTypeBinding(field.Type, env)
		}
		for _, nm := range field.Names {
			if nm == nil || nm.Name == "" || nm.Name == "_" {
				continue
			}
			out = append(out, seeded{nm.Name, b, ok})
		}
	}
	for _, sd := range out {
		if sd.ok {
			env[sd.name] = sd.b
		} else {
			delete(env, sd.name)
		}
	}
}

// declaredNamesIn returns the names a statement list declares in ITS OWN
// scope (`:=` left-hand identifiers, `var`/`const` names) -- not those of
// nested blocks, which are handled when that block is walked.
func declaredNamesIn(stmts []ast.Stmt) map[string]bool {
	out := map[string]bool{}
	for _, stmt := range stmts {
		switch s := stmt.(type) {
		case *ast.AssignStmt:
			if s.Tok == token.DEFINE {
				for _, lhs := range s.Lhs {
					if id, ok := lhs.(*ast.Ident); ok && id.Name != "_" {
						out[id.Name] = true
					}
				}
			}
		case *ast.DeclStmt:
			if gd, ok := s.Decl.(*ast.GenDecl); ok {
				for _, spec := range gd.Specs {
					if vs, ok := spec.(*ast.ValueSpec); ok {
						for _, nm := range vs.Names {
							if nm != nil && nm.Name != "_" {
								out[nm.Name] = true
							}
						}
					}
					// PVIZ-234: a local type is scoped to its block too.
					if ts, ok := spec.(*ast.TypeSpec); ok && ts.Name != nil && ts.Name.Name != "_" {
						out[ts.Name.Name] = true
					}
				}
			}
		case *ast.LabeledStmt:
			for k := range declaredNamesIn([]ast.Stmt{s.Stmt}) {
				out[k] = true
			}
		}
	}
	return out
}

// restoreScope ends a block scope: names the block itself declared go back
// to the enclosing scope's binding (or none), so a shadowing inner variable
// never leaks its binding to the outer one.
func restoreScope(outer, inner map[string]goBinding, declared map[string]bool) {
	for k := range declared {
		if b, ok := outer[k]; ok {
			inner[k] = b
		} else {
			delete(inner, k)
		}
	}
}

// assignedNamesIn returns every identifier that may be (re)bound anywhere
// inside the given nodes, including nested blocks and function literals.
func assignedNamesIn(nodes ...ast.Node) map[string]bool {
	out := map[string]bool{}
	add := func(e ast.Expr) {
		if id, ok := e.(*ast.Ident); ok && id.Name != "_" {
			out[id.Name] = true
		}
	}
	for _, node := range nodes {
		if node == nil {
			continue
		}
		ast.Inspect(node, func(n ast.Node) bool {
			switch s := n.(type) {
			case *ast.AssignStmt:
				for _, lhs := range s.Lhs {
					add(lhs)
				}
			case *ast.ValueSpec:
				for _, nm := range s.Names {
					add(nm)
				}
			case *ast.RangeStmt:
				add(s.Key)
				add(s.Value)
			case *ast.IncDecStmt:
				add(s.X)
			}
			return true
		})
	}
	return out
}

// mergeBinding is the binding that holds after control flow joins two
// paths: the binding itself if both agree exactly, else -- if both still
// carry the same static declared type -- only that static type.
func mergeBinding(a goBinding, aOk bool, b goBinding, bOk bool) (goBinding, bool) {
	if !aOk || !bOk {
		return goBinding{}, false
	}
	if a == b {
		return a, true
	}
	// Both paths agree on the variable's static type (named, or -- PVIZ-217
	// -- symbolic, e.g. the declared result of the `:=` producer): keep it.
	if k := a.staticKey(); k != "" && k == b.staticKey() {
		return a.staticOnly()
	}
	return goBinding{}, false
}

// dropChanged merges env with every given branch-end environment
// (conservative join for constructs whose branches may or may not run).
func dropChanged(env map[string]goBinding, branches ...map[string]goBinding) {
	for _, br := range branches {
		for k, v := range env {
			bv, ok := br[k]
			if m, keep := mergeBinding(v, true, bv, ok); keep {
				env[k] = m
			} else {
				delete(env, k)
			}
		}
	}
}

// weakenToStatic replaces the binding of each name with its static declared
// type only (or removes it): used for names a loop may rebind.
func weakenToStatic(env map[string]goBinding, names map[string]bool) {
	for k := range names {
		if b, ok := env[k]; ok {
			if sb, keep := b.staticOnly(); keep {
				env[k] = sb
				continue
			}
		}
		delete(env, k)
	}
}

// bindingFromValue derives the new dynamic binding of a single-value
// assignment/initialization from its right-hand side, or ok=false if the
// value's dynamic type is not established by it.
func bindingFromValue(rhs ast.Expr, env map[string]goBinding, ctx *goWalkCtx) (goBinding, bool) {
	// `(&T{})` -- required for a composite literal in an if/for/switch
	// header -- is the same value.
	rhs = unparen(rhs)
	if cb, ok := containerValueOf(rhs, env, ctx); ok {
		return cb, true
	}
	if call, isCall := rhs.(*ast.CallExpr); isCall {
		// accuracy overhaul: `x := new(T)` / `x := new(pkg.T)` -- the predeclared `new` (not shadowed) yields a *T, the
		// same exact static type as `&T{}`; without this it was read as a call of a function named `new`.
		if nid, isNew := call.Fun.(*ast.Ident); isNew && nid.Name == "new" && len(call.Args) == 1 &&
			!ctx.isLocal("new") && !ctx.pkgNames["new"] {
			if _, boundNew := env["new"]; !boundNew {
				if b, ok := typeBindingOf(call.Args[0], env); ok {
					if b.kind == "typed" {
						return goBinding{kind: "typed", declQualifier: b.declQualifier, declTypeSimple: b.declTypeSimple}, true
					}
					return b, true
				}
			}
		}
		_, boundFn := env[identName(call.Fun)]
		if q, fn, ok := callIdentity(rhs); ok && (q == "" || isImportQualifier(q, env, ctx)) && !(q == "" && (ctx.isLocal(fn) || boundFn)) {
			// PVIZ-217: `x := F()` gives x the static type of F's declared
			// result, kept after the producer binding itself is weakened.
			return goBinding{kind: "producer", qualifier: q, funcName: fn, chain: baseChain("result", q, fn, 0, 0)}, true
		}
		// PVIZ-217: a method call `x.M()` (any receiver expression with an
		// established static type): the method's declared result. PVIZ-234:
		// also a call through a func-typed local `f()` / field `s.fn()`.
		if c := callResultChain(call, 0, 0, env, ctx, 0); c != "" {
			return goBinding{kind: "derived", chain: c}, true
		}
		return goBinding{}, false
	}
	if b, ok := singleValueStaticOf(rhs, env); ok {
		return b, true
	}
	if q, n, ok := packageVarRef(rhs, env, ctx); ok {
		// PVIZ-200: a copy of a package-level variable has that
		// variable's static type.
		return goBinding{kind: "pkgvar", varQualifier: q, varName: n, varIsStatic: true}, true
	}
	if aliasIdent, isAlias := rhs.(*ast.Ident); isAlias {
		if b, bound := env[aliasIdent.Name]; bound && !b.isTypeName() {
			b.isRecv = false // a copy of the receiver is an ordinary local
			return b, true
		}
		return goBinding{}, false
	}
	if b, ok := compositeBindingOf(rhs, env); ok {
		// PVIZ-042: `x := Type{...}` / `x := &Type{...}` / `x :=
		// pkg.Type{...}` -- the composite literal's own type is exact and
		// static, the same structural proof already trusted for
		// producer-hint return-type evidence. PVIZ-234: a local type's
		// literal is its local-type chain.
		return b, true
	}
	if lit, isLit := rhs.(*ast.FuncLit); isLit {
		// PVIZ-234: `f := func() *T {...}` -- the literal's signature.
		return funcTypeBinding(lit.Type, env)
	}
	// PVIZ-217: a struct-field selector, an element of one, ... (static).
	if c := staticChainOfExpr(rhs, env, ctx, 0); c != "" {
		return goBinding{kind: "derived", chain: c}, true
	}
	return goBinding{}, false
}

func unparen(e ast.Expr) ast.Expr {
	for {
		pe, isParen := e.(*ast.ParenExpr)
		if !isParen {
			return e
		}
		e = pe.X
	}
}

// singleValueStaticOf returns the exact static binding of a value whose
// type is fixed by its own shape (PVIZ-200): a type assertion `x.(T)` to a
// (pointer to a) named type, an element read `xs[i]` / `m[k]` of a known
// container variable, or a receive `<-ch` from a known channel. Also used
// for the first value of the comma-ok forms of the same expressions.
func singleValueStaticOf(rhs ast.Expr, env map[string]goBinding) (goBinding, bool) {
	b, ok := singleValueTypeOf(rhs, env)
	if !ok {
		return goBinding{}, false
	}
	if b.kind == "derived" {
		return b, true // PVIZ-234: a local type (static by construction)
	}
	// The value's type, not (yet) the receiving variable's static type:
	// `:=` adds it, `=` keeps the variable's own (see walkGoStmt).
	return goBinding{kind: "typed", declQualifier: b.declQualifier, declTypeSimple: b.declTypeSimple}, true
}

func singleValueTypeOf(rhs ast.Expr, env map[string]goBinding) (goBinding, bool) {
	switch v := unparen(rhs).(type) {
	case *ast.TypeAssertExpr:
		if v.Type == nil {
			return goBinding{}, false // `x.(type)` outside a type switch
		}
		if identName(v.Type) == "nil" {
			return goBinding{}, false
		}
		// PVIZ-234: in scope (local type / type parameter / instantiation).
		return typeBindingOf(v.Type, env)
	case *ast.IndexExpr:
		if id, isIdent := unparen(v.X).(*ast.Ident); isIdent {
			if c, bound := env[id.Name]; bound && c.kind == "container" && c.container != "chan" {
				return elemBinding(c, false)
			}
		}
	case *ast.UnaryExpr:
		if v.Op == token.ARROW {
			if id, isIdent := unparen(v.X).(*ast.Ident); isIdent {
				if c, bound := env[id.Name]; bound && c.kind == "container" && c.container == "chan" {
					return elemBinding(c, true)
				}
			}
		}
	}
	return goBinding{}, false
}

// multiValueBindings returns the per-position bindings of a multi-value
// assignment `a, b, ... = rhs` with a single right-hand expression
// (PVIZ-200): a call `F()` / `pkg.F()` binds position i to "result i of n"
// of that call (typed later only from F's declared results), and the
// comma-ok forms (`x.(T)`, `m[k]`, `<-ch`) bind position 0 to their value.
// A position that is not established is reported ok=false.
func multiValueBindings(rhs ast.Expr, n int, env map[string]goBinding, ctx *goWalkCtx) []struct {
	b  goBinding
	ok bool
} {
	out := make([]struct {
		b  goBinding
		ok bool
	}, n)
	rhs = unparen(rhs)
	if call, isCall := rhs.(*ast.CallExpr); isCall {
		_, boundFn := env[identName(call.Fun)]
		if q, fn, ok := callIdentity(rhs); ok && (q == "" || isImportQualifier(q, env, ctx)) && !(q == "" && (ctx.isLocal(fn) || boundFn)) {
			for i := range out {
				out[i].b = goBinding{
					kind: "producer", qualifier: q, funcName: fn, resultIndex: i, resultCount: n,
					chain: baseChain("result", q, fn, i, n),
				}
				out[i].ok = true
			}
			return out
		}
		// PVIZ-217: `a, b := x.M()` -- result i of n of M's declared results
		// (PVIZ-234: also of a func-typed local `f()` / field `s.fn()`).
		for i := range out {
			if c := callResultChain(call, i, n, env, ctx, 0); c != "" {
				out[i].b, out[i].ok = goBinding{kind: "derived", chain: c}, true
			}
		}
		return out
	}
	if n == 2 {
		if b, ok := singleValueStaticOf(rhs, env); ok {
			out[0].b, out[0].ok = b, true
		} else {
			switch rhs.(type) {
			case *ast.IndexExpr, *ast.UnaryExpr:
				// PVIZ-217: comma-ok `v, ok := s.m[k]` / `<-s.ch`.
				if c := staticChainOfExpr(rhs, env, ctx, 0); c != "" {
					out[0].b, out[0].ok = goBinding{kind: "derived", chain: c}, true
				}
			}
		}
	}
	return out
}
