// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/results.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"sort"
)

// extractReceiverBinds is the PVIZ-071 (PASS-21) entry point: for every
// top-level function/method, thread a bounded local receiver-binding
// environment through its body and emit one ReceiverBindRef per
// `local.Method(...)` call site whose receiver is, at that point,
// unambiguously known to hold the result of exactly one call expression
// (or, PVIZ-042/PVIZ-103, to have an exact declared type).
func extractReceiverBinds(fset *token.FileSet, file *ast.File) ([]ReceiverBindRef, []LocalTypeRef) {
	var out []ReceiverBindRef
	importNames := fileImportNames(file)
	pkgNames := fileNonVarNames(file)
	localIDs := localTypeIDs(file) // PVIZ-234
	for _, decl := range file.Decls {
		fd, ok := decl.(*ast.FuncDecl)
		if !ok || fd.Name == nil || fd.Body == nil {
			continue
		}
		recvType := ""
		if fd.Recv != nil && len(fd.Recv.List) > 0 {
			recvType, _ = receiverTypeName(fd.Recv.List[0].Type)
		}
		ctx := &goWalkCtx{
			fset: fset, callerName: fd.Name.Name, callerRecv: recvType,
			paths: closurePaths(fd.Body), escaped: map[string]bool{}, out: &out,
			locals: funcLocals(fd.Recv, fd.Type, fd.Body), importNames: importNames, pkgNames: pkgNames,
			localIDs: localIDs,
		}
		ast.Inspect(fd.Body, func(n ast.Node) bool {
			switch x := n.(type) {
			case *ast.FuncLit:
				for k := range assignedNamesIn(x.Body) {
					ctx.escaped[k] = true
				}
				// PASS-58: `&name` inside a closure also lets the outer
				// variable be rebound through the pointer.
				for k := range addressTakenIn(x.Body) {
					ctx.escaped[k] = true
				}
				return false
			case *ast.UnaryExpr:
				if name := identName(x.X); x.Op == token.AND && name != "" {
					ctx.escaped[name] = true
				}
			}
			return true
		})
		env := map[string]goBinding{}
		// PVIZ-234 (PASS-91): type parameters of a generic function or
		// receiver shadow package-level names in the whole signature/body.
		seedTypeParams(env, recvTypeParamNames(fd.Recv))
		if fd.Type != nil {
			seedTypeParams(env, typeParamNames(fd.Type.TypeParams))
		}
		// PVIZ-042: seed the environment with each parameter's own exact
		// declared type (never the receiver's -- that is `recvType` above,
		// a distinct, already-resolved identity). A parameter shadowed by a
		// `var`/`:=` of the same name inside the body simply overwrites this
		// entry via the normal walkGoBinds env-assignment path below.
		seedParamBindings(env, fd.Type)
		// PVIZ-217: the receiver's static type roots field/method chains.
		if fd.Recv != nil && len(fd.Recv.List) > 0 && len(fd.Recv.List[0].Names) > 0 {
			if nm := fd.Recv.List[0].Names[0]; nm != nil && nm.Name != "" && nm.Name != "_" {
				// PVIZ-234: a generic receiver `*Stack[T]` too (members naming
				// T are never typed by the resolver).
				if rb, ok := typeBindingOf(fd.Recv.List[0].Type, env); ok && rb.kind == "typed" && rb.declQualifier == "" {
					rb.isRecv = true
					env[nm.Name] = rb
				}
			}
		}
		walkGoBinds(fd.Body.List, env, ctx)
	}
	// PVIZ-189 (PASS-81): function literals of package-level initializers,
	// attributed to `<pkgvar:NAME>` (packageLiteralOwners) and walked as
	// closures with no captured local (every free name is package-level).
	// PVIZ-236 (PASS-91): the initializer expression itself too -- `var x =
	// reg.Add(...)` binds its receiver calls to `<pkgvar:x>` directly (no
	// closure), every free name again package-level.
	owners, values := packageLiteralOwners(file)
	for _, owner := range owners {
		ctx := &goWalkCtx{
			fset: fset, callerName: owner, paths: closurePathsIn(values[owner]...),
			escaped: map[string]bool{}, out: &out,
			locals: map[string]bool{}, importNames: importNames, pkgNames: pkgNames,
			localIDs: localIDs,
		}
		for _, v := range values[owner] {
			emitReceiverCallsIn(v, map[string]goBinding{}, ctx)
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		if out[i].Line != out[j].Line {
			return out[i].Line < out[j].Line
		}
		if out[i].CallerName != out[j].CallerName {
			return out[i].CallerName < out[j].CallerName
		}
		if out[i].Closure != out[j].Closure {
			return out[i].Closure < out[j].Closure
		}
		if out[i].Qualifier != out[j].Qualifier {
			return out[i].Qualifier < out[j].Qualifier
		}
		return out[i].Method < out[j].Method
	})
	locals := localIDs.refs
	sort.SliceStable(locals, func(i, j int) bool { return localIDs.ord[locals[i].ID] < localIDs.ord[locals[j].ID] })
	return out, locals
}

// resultRefsOf expands a result list into one TypeEmbedRef per value.
func resultRefsOf(fl *ast.FieldList) []TypeEmbedRef {
	out := []TypeEmbedRef{}
	if fl == nil {
		return out
	}
	for _, f := range fl.List {
		n := len(f.Names)
		if n == 0 {
			n = 1
		}
		r := embedRefOf(f.Type)
		for i := 0; i < n; i++ {
			out = append(out, r)
		}
	}
	return out
}

// resultTextsOf renders every result value's type (one entry per value;
// "" when not renderable); imports as for renderTypeWith.
func resultTextsOf(fl *ast.FieldList, imports map[string]string) []string {
	out := []string{}
	if fl == nil {
		return out
	}
	for _, f := range fl.List {
		n := len(f.Names)
		if n == 0 {
			n = 1
		}
		text, ok := renderTypeWith(f.Type, imports)
		if !ok {
			text = ""
		}
		for i := 0; i < n; i++ {
			out = append(out, text)
		}
	}
	return out
}

// varInitStatic is the static type of a package-level variable initialized
// by value (PVIZ-217) -- position idx of cnt for `var a, b = F()` (cnt 0:
// one value per name): a container composite literal's rendered type
// (Source "composite"), else the initializer's symbolic static type
// (Source "chain"); ("", nil, "") when not established.
func varInitStatic(v ast.Expr, idx, cnt int, pctx *goWalkCtx, imports map[string]string) (string, *ChainRef, string) {
	v = unparen(v)
	if cnt == 0 {
		if lit, isLit := v.(*ast.FuncLit); isLit {
			// PVIZ-234 (PASS-91): `var hook = func() *T {...}` -- the
			// literal's signature, so `hook()` results can be typed.
			if text, ok := renderTypeWith(lit.Type, imports); ok {
				return text, nil, "literal"
			}
			return "", nil, ""
		}
		if lit, isLit := v.(*ast.CompositeLit); isLit && lit.Type != nil {
			if _, isContainer := containerTypeOf(lit.Type, nil); isContainer {
				if text, ok := renderTypeWith(lit.Type, imports); ok {
					return text, nil, "composite"
				}
			}
		}
		if c := chainRefOf(staticChainOfExpr(v, map[string]goBinding{}, pctx, 0)); c != nil {
			return "", c, "chain"
		}
		return "", nil, ""
	}
	if call, isCall := v.(*ast.CallExpr); isCall {
		if c := chainRefOf(callResultChain(call, idx, cnt, map[string]goBinding{}, pctx, 0)); c != nil {
			return "", c, "chain"
		}
	}
	return "", nil, ""
}

// extractFuncResultsAndVars is PVIZ-200's static-type evidence: see
// FuncResultRef / VarDeclRef.
func extractFuncResultsAndVars(fset *token.FileSet, file *ast.File) (funcs []FuncResultRef, vars []VarDeclRef) {
	pctx := &goWalkCtx{locals: map[string]bool{}, importNames: fileImportNames(file), pkgNames: fileNonVarNames(file)}
	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			if d.Recv != nil || d.Name == nil || d.Name.Name == "" || d.Type == nil {
				continue
			}
			ln, _ := posLineCol(fset, d.Pos())
			funcs = append(funcs, FuncResultRef{
				Name:        d.Name.Name,
				Generic:     d.Type.TypeParams != nil && len(d.Type.TypeParams.List) > 0,
				Results:     resultRefsOf(d.Type.Results),
				ResultTypes: resultTextsOf(d.Type.Results, nil),
				Line:        ln,
				TypeParams:  typeParamNames(d.Type.TypeParams),
			})
		case *ast.GenDecl:
			if d.Tok != token.VAR {
				continue
			}
			for _, spec := range d.Specs {
				vs, ok := spec.(*ast.ValueSpec)
				if !ok {
					continue
				}
				for i, nm := range vs.Names {
					if nm == nil || nm.Name == "" || nm.Name == "_" {
						continue
					}
					ln, _ := posLineCol(fset, nm.Pos())
					ref := VarDeclRef{Name: nm.Name, Line: ln}
					if vs.Type != nil {
						if r := embedRefOf(vs.Type); r.Ok {
							ref.Type, ref.Source = r, "declared"
						} else if text, ok := renderGoType(vs.Type); ok {
							ref.TypeText, ref.Source = text, "declared"
						}
					} else if len(vs.Values) == len(vs.Names) {
						if q, tn, isPtr, ok := compositeLitType(vs.Values[i]); ok {
							ref.Type = TypeEmbedRef{Qualifier: q, Name: tn, IsPointer: isPtr, Ok: true}
							ref.Source = "composite"
						} else {
							ref.TypeText, ref.Chain, ref.Source = varInitStatic(vs.Values[i], 0, 0, pctx, nil)
						}
					} else if len(vs.Values) == 1 {
						ref.TypeText, ref.Chain, ref.Source = varInitStatic(vs.Values[0], i, len(vs.Names), pctx, nil)
					}
					vars = append(vars, ref)
				}
			}
		}
	}
	return funcs, vars
}

// compositeLitType extracts (qualifier, typeSimple, isPointer) from an
// expression if (and only if) it is a bare `Type{...}` or `&Type{...}` /
// `pkg.Type{...}` or `&pkg.Type{...}` composite literal. Returns ok=false
// for anything else (slice/map/array literals, calls, identifiers, etc.) --
// never a guess.
func compositeLitType(expr ast.Expr) (qualifier string, typeSimple string, isPointer bool, ok bool) {
	e := expr
	if u, isUnary := expr.(*ast.UnaryExpr); isUnary && u.Op == token.AND {
		e = u.X
		isPointer = true
	}
	lit, isLit := e.(*ast.CompositeLit)
	if !isLit || lit.Type == nil {
		return "", "", false, false
	}
	switch t := lit.Type.(type) {
	case *ast.Ident:
		return "", t.Name, isPointer, t.Name != ""
	case *ast.SelectorExpr:
		if id, isIdent := t.X.(*ast.Ident); isIdent && t.Sel != nil {
			return id.Name, t.Sel.Name, isPointer, id.Name != "" && t.Sel.Name != ""
		}
	}
	return "", "", false, false
}
