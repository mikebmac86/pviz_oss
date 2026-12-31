// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/callrefs.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"sort"
	"strconv"
	"strings"
	"unicode/utf8"
)

// emitCallRefs appends one CallRef per call expression inside node, the
// innermost function literal of each naming the Closure (paths).
func emitCallRefs(fset *token.FileSet, node ast.Node, closure string, paths map[*ast.FuncLit]string,
	callerName, recvType string, recvPtr bool, recvVarName string, shadows []posRange, out *[]CallRef, ac *argFactCtx) {
	// FW-08 (pass F02): calls that are another call's receiver carry Col.
	chainRecv := map[*ast.CallExpr]bool{}
	localLits := singleFuncLitBindings(node)
	var walk func(body ast.Node, closure string)
	walk = func(body ast.Node, closure string) {
		ast.Inspect(body, func(n ast.Node) bool {
			switch x := n.(type) {
			case *ast.FuncLit:
				if x.Body != nil {
					walk(x.Body, paths[x])
				}
				return false
			case *ast.CallExpr:
				var ref CallRef
				switch fn := x.Fun.(type) {
				case *ast.Ident:
					if fn.Name == "" {
						return true
					}
					ln, _ := posLineCol(fset, x.Pos())
					ref = CallRef{
						CallerName:    callerName,
						CallerRecv:    recvType,
						CallerRecvPtr: recvPtr,
						Closure:       closure,
						Kind:          "call",
						Name:          fn.Name,
						Line:          ln,
					}
					if fn.Obj != nil {
						var targets []string
						for _, lit := range localLits[fn.Obj] {
							if paths[lit] == "" {
								targets = nil
								break
							}
							targets = append(targets, paths[lit])
						}
						if len(targets) == 1 {
							ref.LocalFunc = targets[0]
						} else if len(targets) > 1 {
							ref.LocalFuncs = targets
						} else if _, isParam := fn.Obj.Decl.(*ast.Field); isParam && fn.Obj.Kind == ast.Var {
							ref.ParamFunc = true
						}
					}

				case *ast.SelectorExpr:
					if fn.Sel == nil || fn.Sel.Name == "" {
						return true
					}
					id, ok := unparen(fn.X).(*ast.Ident)
					if !ok {
						// PVIZ-234 (PASS-91): a non-identifier receiver.
						ln, _ := posLineCol(fset, x.Pos())
						ref = CallRef{
							CallerName:    callerName,
							CallerRecv:    recvType,
							CallerRecvPtr: recvPtr,
							Closure:       closure,
							Kind:          "method_call",
							Qualifier:     receiverExprText(fn.X),
							Name:          fn.Sel.Name,
							Line:          ln,
							ReceiverExpr:  true,
						}
						if inner, isCall := unparen(fn.X).(*ast.CallExpr); isCall {
							chainRecv[inner] = true
						}
						break
					}
					if id.Name == "" {
						return true
					}
					ln, _ := posLineCol(fset, x.Pos())
					ref = CallRef{
						CallerName:     callerName,
						CallerRecv:     recvType,
						CallerRecvPtr:  recvPtr,
						Closure:        closure,
						Kind:           "method_call",
						Qualifier:      id.Name,
						Name:           fn.Sel.Name,
						IsSelfReceiver: recvVarName != "" && id.Name == recvVarName && !inRanges(shadows, id.Pos()),
						Line:           ln,
					}
				default:
					return true
				}
				if ac != nil {
					ac.decorate(&ref, x, closure, paths, recvVarName, shadows, chainRecv[x])
				}
				*out = append(*out, ref)
			}
			return true
		})
	}
	walk(node, closure)
}

// singleFuncLitBindings (accuracy overhaul, Go): the local variables of body
// (go/parser objects) whose only value anywhere in body is one function
// literal -- `f := func(..) {..}`, `var f = func(..) {..}`, or `var f func(..)`
// and then one `f = func(..) {..}` (a recursive literal). A variable assigned
// anything else or twice, assigned from a multi-value call, ranged over, or
// whose address is taken is left out; a parameter has no assignment in body
// and so never appears. Also the value variable of a `range` over a map /
// slice / array LITERAL whose every element is a function literal (`for _, f
// := range map[string]func(){"a": func() {..}, ..}`): it holds one of them.
func singleFuncLitBindings(body ast.Node) map[*ast.Object][]*ast.FuncLit {
	lits := map[*ast.Object][]*ast.FuncLit{}
	bad := map[*ast.Object]bool{}
	note := func(e ast.Expr, v ast.Expr) {
		id, ok := e.(*ast.Ident)
		if !ok || id.Obj == nil || id.Obj.Kind != ast.Var {
			return
		}
		fl, isLit := unparen(v).(*ast.FuncLit)
		if v == nil || !isLit || lits[id.Obj] != nil {
			bad[id.Obj] = true
			return
		}
		lits[id.Obj] = []*ast.FuncLit{fl}
	}
	rangeLits := func(x ast.Expr) []*ast.FuncLit {
		cl, ok := unparen(x).(*ast.CompositeLit)
		if !ok || len(cl.Elts) == 0 {
			return nil
		}
		out := make([]*ast.FuncLit, 0, len(cl.Elts))
		for _, e := range cl.Elts {
			if kv, isKV := e.(*ast.KeyValueExpr); isKV {
				e = kv.Value
			}
			fl, isLit := unparen(e).(*ast.FuncLit)
			if !isLit {
				return nil
			}
			out = append(out, fl)
		}
		return out
	}
	if body == nil {
		return lits
	}
	ast.Inspect(body, func(n ast.Node) bool {
		switch x := n.(type) {
		case *ast.AssignStmt:
			for i, l := range x.Lhs {
				if len(x.Lhs) == len(x.Rhs) && (x.Tok == token.DEFINE || x.Tok == token.ASSIGN) {
					note(l, x.Rhs[i])
				} else {
					note(l, nil)
				}
			}
		case *ast.ValueSpec:
			if len(x.Values) == 0 {
				return true
			}
			for i, id := range x.Names {
				if len(x.Values) == len(x.Names) {
					note(id, x.Values[i])
				} else {
					note(id, nil)
				}
			}
		case *ast.RangeStmt:
			note(x.Key, nil)
			fls := rangeLits(x.X)
			id, isID := x.Value.(*ast.Ident)
			if fls != nil && isID && id.Obj != nil && id.Obj.Kind == ast.Var && lits[id.Obj] == nil && x.Tok == token.DEFINE {
				lits[id.Obj] = fls
			} else {
				note(x.Value, nil)
			}
		case *ast.UnaryExpr:
			if x.Op == token.AND {
				note(unparen(x.X), nil)
			}
		case *ast.IncDecStmt:
			note(unparen(x.X), nil)
		}
		return true
	})
	for o := range bad {
		delete(lits, o)
	}
	return lits
}

// argFactCtx carries the per-declaration scope facts the FW-08/FW-09
// argument summaries need (pass F02): how often each name is declared or
// assigned anywhere in the enclosing declaration (parameters, results,
// receiver, `:=`, `var`, `=`, range variables, inc/dec, address-taken and
// nested literal parameters all count), the declaration's single-value
// local constants, the file's package-level constants and the
// `x := call` assignments whose name is declared exactly once.
type argFactCtx struct {
	fset        *token.FileSet
	counts      map[string]int
	localConsts map[string]GoArgRef
	fileConsts  map[string]GoArgRef
	assigned    map[*ast.CallExpr]string
	argParams   map[string]bool // parameter names of callback literals
}

func basicLitArg(lit *ast.BasicLit) GoArgRef {
	a := GoArgRef{}
	switch lit.Kind {
	case token.STRING:
		a.Kind = "string"
		if v, err := strconv.Unquote(lit.Value); err == nil {
			a.Value = v
		} else {
			a.Value = lit.Value
		}
	case token.INT:
		a.Kind, a.Value = "int", lit.Value
	case token.FLOAT:
		a.Kind, a.Value = "float", lit.Value
	case token.CHAR:
		a.Kind, a.Value = "char", lit.Value
	case token.IMAG:
		a.Kind, a.Value = "imag", lit.Value
	default:
		a.Kind = "other"
	}
	if len(a.Value) > maxArgText {
		v := a.Value
		for len(v) > maxArgText {
			_, size := utf8.DecodeLastRuneInString(v)
			v = v[:len(v)-size]
		}
		a.Value, a.Truncated = v, true
	}
	return a
}

// packageConsts lists the file's package-level constants whose value is a
// single basic literal (no iota, no typed expression), by name. A name
// declared twice in the file is dropped.
func packageConsts(file *ast.File) map[string]GoArgRef {
	out := map[string]GoArgRef{}
	dup := map[string]bool{}
	// Phase 7 (2026-12-02): a const whose value is a `+` of string literals and other constants of the file
	// (`const orders = base + "/api/orders"`) is folded once those are known, in any declaration order.
	pending := map[string]ast.Expr{}
	for _, decl := range file.Decls {
		gd, ok := decl.(*ast.GenDecl)
		if !ok || (gd.Tok != token.CONST && gd.Tok != token.VAR) {
			continue
		}
		for _, spec := range gd.Specs {
			vs, ok := spec.(*ast.ValueSpec)
			if !ok {
				continue
			}
			for i, nm := range vs.Names {
				if nm == nil || nm.Name == "_" {
					continue
				}
				if _, seen := out[nm.Name]; seen || dup[nm.Name] {
					dup[nm.Name] = true
					delete(out, nm.Name)
					continue
				}
				if gd.Tok != token.CONST || len(vs.Values) != len(vs.Names) {
					dup[nm.Name] = true // a var or an implicit-repeat const: never a constant fact
					continue
				}
				if lit, isLit := unparen(vs.Values[i]).(*ast.BasicLit); isLit {
					out[nm.Name] = basicLitArg(lit)
				} else if bin, isBin := unparen(vs.Values[i]).(*ast.BinaryExpr); isBin && bin.Op == token.ADD {
					pending[nm.Name] = bin
				}
			}
		}
	}
	for changed := true; changed; {
		changed = false
		for name, e := range pending {
			if dup[name] {
				delete(pending, name)
				continue
			}
			if v, truncated, ok := foldConstString(e, out); ok {
				out[name] = GoArgRef{Kind: "string", Value: v, Truncated: truncated}
				delete(pending, name)
				changed = true
			}
		}
	}
	return out
}

// foldConstString is the text of a `+` of string literals and known string constants; ok=false when any operand
// is something else (or not known yet).
func foldConstString(e ast.Expr, consts map[string]GoArgRef) (string, bool, bool) {
	switch x := unparen(e).(type) {
	case *ast.BinaryExpr:
		if x.Op != token.ADD {
			return "", false, false
		}
		l, lt, lok := foldConstString(x.X, consts)
		r, rt, rok := foldConstString(x.Y, consts)
		if !lok || !rok || lt {
			return "", false, false
		}
		return l + r, rt, true
	case *ast.BasicLit:
		if x.Kind == token.STRING {
			a := basicLitArg(x)
			return a.Value, a.Truncated, true
		}
	case *ast.Ident:
		if c, ok := consts[x.Name]; ok && c.Kind == "string" {
			return c.Value, c.Truncated, true
		}
	}
	return "", false, false
}

// fileStringConsts: the file's package-level string constants with their whole text (Phase 7), so a constant
// of another package (`config.Base`) can be read where it is used.
func fileStringConsts(file *ast.File) map[string]string {
	out := map[string]string{}
	for name, c := range packageConsts(file) {
		if c.Kind == "string" && !c.Truncated {
			out[name] = c.Value
		}
	}
	if len(out) == 0 {
		return nil
	}
	return out
}

// declFactsOf computes argFactCtx counts / local constants / assigned-once
// call results for one declaration (a FuncDecl, or a package-level
// initializer's value expressions).
func declFactsOf(fset *token.FileSet, fileConsts map[string]GoArgRef, nodes ...ast.Node) *argFactCtx {
	ac := &argFactCtx{fset: fset, counts: map[string]int{}, localConsts: map[string]GoArgRef{},
		fileConsts: fileConsts, assigned: map[*ast.CallExpr]string{}}
	bump := func(e ast.Expr, n int) {
		if id, ok := unparen(e).(*ast.Ident); ok && id.Name != "" && id.Name != "_" {
			ac.counts[id.Name] += n
		}
	}
	fields := func(fl *ast.FieldList) {
		if fl == nil {
			return
		}
		for _, f := range fl.List {
			for _, nm := range f.Names {
				bump(nm, 1)
			}
		}
	}
	defines := map[string]*ast.CallExpr{}
	constLits := map[string]GoArgRef{}
	// A function literal passed directly as a call argument (a callback:
	// `r.Route("/x", func(r chi.Router) {...})`) declares its parameters in
	// its own scope only; they are listed on its GoArgRef (Params) and kept
	// out of the declaration-wide counts. Every other literal's parameters
	// count like any other declaration.
	argLits := map[*ast.FuncLit]bool{}
	ac.argParams = map[string]bool{}
	for _, node := range nodes {
		if node == nil {
			continue
		}
		ast.Inspect(node, func(n ast.Node) bool {
			switch x := n.(type) {
			case *ast.CallExpr:
				for _, a := range x.Args {
					if lit, ok := unparen(a).(*ast.FuncLit); ok {
						argLits[lit] = true
					}
				}
			case *ast.FuncDecl:
				fields(x.Recv)
				fields(x.Type.Params)
				fields(x.Type.Results)
				fields(x.Type.TypeParams)
			case *ast.FuncLit:
				if argLits[x] {
					for _, fl := range []*ast.FieldList{x.Type.Params, x.Type.Results} {
						if fl == nil {
							continue
						}
						for _, f := range fl.List {
							for _, nm := range f.Names {
								if nm != nil {
									ac.argParams[nm.Name] = true
								}
							}
						}
					}
					break
				}
				fields(x.Type.Params)
				fields(x.Type.Results)
			case *ast.AssignStmt:
				for _, l := range x.Lhs {
					bump(l, 1)
				}
				if x.Tok == token.DEFINE && len(x.Lhs) == 1 && len(x.Rhs) == 1 {
					if id, ok := x.Lhs[0].(*ast.Ident); ok {
						if call, isCall := unparen(x.Rhs[0]).(*ast.CallExpr); isCall {
							defines[id.Name] = call
						}
					}
				}
			case *ast.ValueSpec:
				for i, nm := range x.Names {
					bump(nm, 1)
					if len(x.Values) == len(x.Names) && nm != nil {
						if call, isCall := unparen(x.Values[i]).(*ast.CallExpr); isCall && len(x.Names) == 1 {
							defines[nm.Name] = call
						}
						if lit, isLit := unparen(x.Values[i]).(*ast.BasicLit); isLit {
							constLits[nm.Name] = basicLitArg(lit)
						}
					}
				}
			case *ast.GenDecl:
				if x.Tok != token.CONST {
					// a var's literal initializer is never a constant fact
					for _, spec := range x.Specs {
						if vs, ok := spec.(*ast.ValueSpec); ok {
							for _, nm := range vs.Names {
								if nm != nil {
									constLits[nm.Name] = GoArgRef{Kind: "-"}
								}
							}
						}
					}
				}
			case *ast.RangeStmt:
				if x.Key != nil {
					bump(x.Key, 1)
				}
				if x.Value != nil {
					bump(x.Value, 1)
				}
			case *ast.IncDecStmt:
				bump(x.X, 2)
			case *ast.UnaryExpr:
				if x.Op == token.AND {
					bump(x.X, 2)
				}
			case *ast.TypeSwitchStmt:
				if as, ok := x.Assign.(*ast.AssignStmt); ok {
					for _, l := range as.Lhs {
						bump(l, 1)
					}
				}
			}
			return true
		})
	}
	for name, call := range defines {
		if ac.counts[name] == 1 {
			ac.assigned[call] = name
		}
	}
	for name, lit := range constLits {
		if ac.counts[name] == 1 && lit.Kind != "-" {
			ac.localConsts[name] = lit
		}
	}
	return ac
}

func (ac *argFactCtx) identArg(id *ast.Ident) GoArgRef {
	a := GoArgRef{Kind: "ident", Name: id.Name}
	if ac.argParams[id.Name] && ac.counts[id.Name] == 0 {
		a.Local = true
		return a
	}
	if ac.counts[id.Name] > 0 {
		if c, ok := ac.localConsts[id.Name]; ok {
			a.Kind, a.Value, a.Truncated = "const_ref", c.Value, c.Truncated
			return a
		}
		a.Local = true
		return a
	}
	if c, ok := ac.fileConsts[id.Name]; ok {
		a.Kind, a.Value, a.Truncated = "const_ref", c.Value, c.Truncated
		return a
	}
	switch id.Name {
	case "true", "false":
		a.Kind, a.Value, a.Name = "bool", id.Name, ""
	case "nil":
		a.Kind, a.Name = "nil", ""
	}
	return a
}

// concatArg folds `a + b + ...` of string literals / constants; any other
// operand renders `{?}` and marks the result Partial. ok=false for a
// non-string expression.
func (ac *argFactCtx) concatArg(e ast.Expr) (string, bool, bool) {
	switch x := unparen(e).(type) {
	case *ast.BinaryExpr:
		if x.Op != token.ADD {
			return "", false, false
		}
		l, lp, lok := ac.concatArg(x.X)
		r, rp, rok := ac.concatArg(x.Y)
		if !lok && !rok {
			return "", false, false
		}
		if !lok {
			l, lp = "{?}", true
		}
		if !rok {
			r, rp = "{?}", true
		}
		return l + r, lp || rp, true
	case *ast.BasicLit:
		if x.Kind == token.STRING {
			a := basicLitArg(x)
			return a.Value, a.Truncated, true
		}
	case *ast.Ident:
		a := ac.identArg(x)
		if a.Kind == "const_ref" {
			return a.Value, false, true
		}
	}
	return "", false, false
}

const maxConcatParts = 8

// concatParts lists the operands of a `+` chain (Phase 7): a string literal, a constant (identArg), a
// qualified name `q.N` (kind selector, Local when q is a local or parameter), anything else kind "other".
// nil when the chain has more than maxConcatParts operands.
func (ac *argFactCtx) concatParts(e ast.Expr) []GoArgRef {
	var ops []ast.Expr
	var flatten func(ast.Expr)
	flatten = func(x ast.Expr) {
		if b, ok := unparen(x).(*ast.BinaryExpr); ok && b.Op == token.ADD {
			flatten(b.X)
			flatten(b.Y)
			return
		}
		ops = append(ops, unparen(x))
	}
	flatten(e)
	if len(ops) > maxConcatParts {
		return nil
	}
	out := make([]GoArgRef, 0, len(ops))
	for i, op := range ops {
		p := GoArgRef{Index: i, Kind: "other"}
		switch x := op.(type) {
		case *ast.BasicLit:
			b := basicLitArg(x)
			p.Kind, p.Value, p.Truncated = b.Kind, b.Value, b.Truncated
		case *ast.Ident:
			b := ac.identArg(x)
			p.Kind, p.Name, p.Value, p.Truncated, p.Local = b.Kind, b.Name, b.Value, b.Truncated, b.Local
		case *ast.SelectorExpr:
			if id, ok := unparen(x.X).(*ast.Ident); ok && x.Sel != nil {
				p.Kind, p.Qualifier, p.Name = "selector", id.Name, x.Sel.Name
				p.Local = ac.counts[id.Name] > 0 || ac.argParams[id.Name]
			}
		}
		out = append(out, p)
	}
	return out
}

func (ac *argFactCtx) argOf(e ast.Expr, idx int, depth int, closure string, paths map[*ast.FuncLit]string,
	recvVarName string, shadows []posRange) GoArgRef {
	ln, col := posLineCol(ac.fset, e.Pos())
	a := GoArgRef{Index: idx, Kind: "other", Line: ln}
	switch x := unparen(e).(type) {
	case *ast.BasicLit:
		b := basicLitArg(x)
		a.Kind, a.Value, a.Truncated = b.Kind, b.Value, b.Truncated
	case *ast.Ident:
		b := ac.identArg(x)
		a.Kind, a.Name, a.Value, a.Truncated, a.Local = b.Kind, b.Name, b.Value, b.Truncated, b.Local
	case *ast.BinaryExpr:
		if v, partial, ok := ac.concatArg(x); ok {
			a.Kind, a.Value, a.Partial = "concat", v, partial
			a.Parts = ac.concatParts(x)
		}
	case *ast.SelectorExpr:
		if x.Sel == nil {
			break
		}
		a.Kind, a.Name = "selector", x.Sel.Name
		if id, ok := unparen(x.X).(*ast.Ident); ok {
			a.Qualifier = id.Name
			a.IsSelfReceiver = recvVarName != "" && id.Name == recvVarName && !inRanges(shadows, id.Pos())
			a.Local = ac.counts[id.Name] > 0 || ac.argParams[id.Name]
		} else {
			a.Qualifier, a.ReceiverExpr = receiverExprText(x.X), true
		}
	case *ast.FuncLit:
		a.Kind = "func_lit"
		if p, ok := paths[x]; ok {
			a.Closure = p
		}
		if x.Type.Params != nil {
			for _, f := range x.Type.Params.List {
				if len(f.Names) == 0 {
					a.Params = append(a.Params, "_")
				}
				for _, nm := range f.Names {
					a.Params = append(a.Params, nm.Name)
				}
			}
		}
	case *ast.CallExpr:
		a.Kind = "call"
		switch fn := x.Fun.(type) {
		case *ast.Ident:
			a.Name = fn.Name
			_, col = posLineCol(ac.fset, fn.Pos())
		case *ast.SelectorExpr:
			if fn.Sel != nil {
				a.Name = fn.Sel.Name
				_, col = posLineCol(ac.fset, fn.Sel.Pos())
			}
			if id, ok := unparen(fn.X).(*ast.Ident); ok {
				a.Qualifier = id.Name
			} else {
				a.Qualifier, a.ReceiverExpr = receiverExprText(fn.X), true
			}
		default:
			a.Qualifier, a.ReceiverExpr = receiverExprText(x.Fun), true
		}
		a.Col = col
		if depth == 0 {
			a.Args, a.ArgsTotal = ac.argsOf(x.Args, depth+1, closure, paths, recvVarName, shadows)
		}
	case *ast.CompositeLit:
		a.Kind = "composite"
		ac.compositeInto(&a, x, depth, closure, paths, recvVarName, shadows)
	case *ast.UnaryExpr:
		if cl, ok := unparen(x.X).(*ast.CompositeLit); ok && x.Op == token.AND {
			a.Kind = "addr_composite"
			ac.compositeInto(&a, cl, depth, closure, paths, recvVarName, shadows)
		}
	}
	if a.Kind == "other" {
		// the expression text (bounded), for diagnostics only
		a.Value = receiverExprText(e)
	}
	return a
}

func (ac *argFactCtx) compositeInto(a *GoArgRef, cl *ast.CompositeLit, depth int, closure string,
	paths map[*ast.FuncLit]string, recvVarName string, shadows []posRange) {
	if cl.Type != nil {
		if t, ok := renderGoType(cl.Type); ok {
			a.Type = t
		} else {
			a.Type = receiverExprText(cl.Type)
		}
	}
	if depth > 0 {
		return
	}
	n := 0
	for _, el := range cl.Elts {
		kv, ok := el.(*ast.KeyValueExpr)
		if !ok {
			continue
		}
		key := ""
		switch k := kv.Key.(type) {
		case *ast.Ident:
			key = k.Name
		case *ast.BasicLit:
			key = basicLitArg(k).Value
		default:
			continue
		}
		if n >= maxCompositeFields {
			a.Truncated = true
			break
		}
		n++
		a.Fields = append(a.Fields, GoFieldRef{Key: key, Value: ac.argOf(kv.Value, 0, depth+1, closure, paths, recvVarName, shadows)})
	}
}

func (ac *argFactCtx) argsOf(args []ast.Expr, depth int, closure string, paths map[*ast.FuncLit]string,
	recvVarName string, shadows []posRange) ([]GoArgRef, int) {
	var out []GoArgRef
	for i, e := range args {
		if i >= maxCallArgs {
			break
		}
		out = append(out, ac.argOf(e, i, depth, closure, paths, recvVarName, shadows))
	}
	total := 0
	if len(args) > len(out) {
		total = len(args)
	}
	return out, total
}

// decorate attaches the FW-08/FW-09 facts to one CallRef (pass F02).
func (ac *argFactCtx) decorate(ref *CallRef, x *ast.CallExpr, closure string, paths map[*ast.FuncLit]string,
	recvVarName string, shadows []posRange, isChainRecv bool) {
	if len(x.Args) > 0 {
		ref.Args, ref.ArgsTotal = ac.argsOf(x.Args, 0, closure, paths, recvVarName, shadows)
	}
	if sel, ok := x.Fun.(*ast.SelectorExpr); ok {
		if inner, isCall := unparen(sel.X).(*ast.CallExpr); isCall {
			r := ac.argOf(inner, 0, 1, closure, paths, recvVarName, shadows)
			r.Index = 0
			ref.Recv = &r
		}
	}
	if len(ref.Args) > 0 || ref.Recv != nil || isChainRecv {
		switch fn := x.Fun.(type) {
		case *ast.Ident:
			_, ref.Col = posLineCol(ac.fset, fn.Pos())
		case *ast.SelectorExpr:
			_, ref.Col = posLineCol(ac.fset, fn.Sel.Pos())
		}
	}
	if name, ok := ac.assigned[x]; ok {
		ref.AssignedTo = name
	}
}

// packageLiteralOwners lists, per package-level `var`/`const` declaration
// of the file, the synthetic caller name owning the function literals of
// its initializer (PVIZ-189): `<pkgvar:h>` for `var h = func() {...}`
// (value i belongs to name i), `<pkgvar:a,b>` for one initializer of
// several names (`var a, b = f(func() {...})`), and one shared `<pkgvar:_>`
// for every blank-named initializer of the file (its literals are numbered
// in source order across them). The owners are in source order.
func packageLiteralOwners(file *ast.File) (names []string, values map[string][]ast.Node) {
	values = map[string][]ast.Node{}
	add := func(owner string, v ast.Expr) {
		if v == nil {
			return
		}
		if _, seen := values[owner]; !seen {
			names = append(names, owner)
		}
		values[owner] = append(values[owner], v)
	}
	for _, decl := range file.Decls {
		gd, ok := decl.(*ast.GenDecl)
		if !ok || (gd.Tok != token.VAR && gd.Tok != token.CONST) {
			continue
		}
		for _, spec := range gd.Specs {
			vs, ok := spec.(*ast.ValueSpec)
			if !ok || len(vs.Values) == 0 {
				continue
			}
			if len(vs.Values) == len(vs.Names) {
				for i, v := range vs.Values {
					nm := "_"
					if vs.Names[i] != nil && vs.Names[i].Name != "" {
						nm = vs.Names[i].Name
					}
					add("<pkgvar:"+nm+">", v)
				}
				continue
			}
			parts := make([]string, 0, len(vs.Names))
			for _, nm := range vs.Names {
				if nm != nil {
					parts = append(parts, nm.Name)
				}
			}
			for _, v := range vs.Values {
				add("<pkgvar:"+strings.Join(parts, ",")+">", v)
			}
		}
	}
	return names, values
}

// extractCallEvidence walks every top-level function/method declaration's
// body and records each call expression together with the enclosing
// function's identity. See CallRef's doc comment for the exact (bounded)
// classification rules. A call inside a nested function literal keeps the
// enclosing named FuncDecl as CallerName/CallerRecv and additionally names
// the innermost literal in Closure (PVIZ-045, PASS-58). Wherever the
// receiver variable's name is redeclared (a literal's own parameter/result,
// PASS-58, or -- PVIZ-190 -- a `:=`/`var` in a nested scope; see
// receiverShadows) `name.M()` is no longer the receiver. Calls inside the
// function literals of package-level `var` initializers (PVIZ-189) are made
// by `<pkgvar:NAME>` (see packageLiteralOwners) with the same closure paths;
// since PVIZ-236 (PASS-91) so are calls made directly by an initializer
// outside any literal (`var x = F()`, `var _ = register(...)`), with no
// Closure. A method_call receiver that is not an identifier (PVIZ-234) is
// recorded with ReceiverExpr and its expression text as Qualifier.
func extractCallEvidence(fset *token.FileSet, file *ast.File) []CallRef {
	var out []CallRef
	fileConsts := packageConsts(file)

	for _, decl := range file.Decls {
		fd, ok := decl.(*ast.FuncDecl)
		if !ok || fd.Name == nil || fd.Body == nil {
			continue
		}

		recvVarName := ""
		recvType := ""
		recvPtr := false
		if fd.Recv != nil && len(fd.Recv.List) > 0 {
			recvType, recvPtr = receiverTypeName(fd.Recv.List[0].Type)
			if len(fd.Recv.List[0].Names) > 0 && fd.Recv.List[0].Names[0] != nil {
				recvVarName = fd.Recv.List[0].Names[0].Name
			}
		}
		emitCallRefs(fset, fd.Body, "", closurePaths(fd.Body), fd.Name.Name, recvType, recvPtr,
			recvVarName, receiverShadows(fd.Body, recvVarName), &out, declFactsOf(fset, fileConsts, fd))
	}

	// PVIZ-236 (PASS-91): every call of an initializer -- made directly by
	// `<pkgvar:NAME>` (Closure "") or inside one of its function literals.
	owners, values := packageLiteralOwners(file)
	for _, owner := range owners {
		paths := closurePathsIn(values[owner]...)
		nodes := make([]ast.Node, 0, len(values[owner]))
		for _, v := range values[owner] {
			nodes = append(nodes, v)
		}
		ac := declFactsOf(fset, fileConsts, nodes...)
		for _, v := range values[owner] {
			emitCallRefs(fset, v, "", paths, owner, "", false, "", nil, &out, ac)
		}
	}

	sort.Slice(out, func(i, j int) bool {
		if out[i].Line != out[j].Line {
			return out[i].Line < out[j].Line
		}
		if out[i].CallerName != out[j].CallerName {
			return out[i].CallerName < out[j].CallerName
		}
		if out[i].Closure != out[j].Closure {
			return out[i].Closure < out[j].Closure
		}
		if out[i].Kind != out[j].Kind {
			return out[i].Kind < out[j].Kind
		}
		if out[i].Qualifier != out[j].Qualifier {
			return out[i].Qualifier < out[j].Qualifier
		}
		return out[i].Name < out[j].Name
	})

	return out
}

// callIdentity extracts (qualifier, funcName, ok) from an expression if (and
// only if) it is a bare call `f(...)` or a selector call `pkg.F(...)` /
// `recv.M(...)`. Returns ok=false for anything else -- never a guess.
func callIdentity(expr ast.Expr) (qualifier string, funcName string, ok bool) {
	call, isCall := expr.(*ast.CallExpr)
	if !isCall {
		return "", "", false
	}
	switch fn := call.Fun.(type) {
	case *ast.Ident:
		if fn.Name == "" {
			return "", "", false
		}
		return "", fn.Name, true
	case *ast.SelectorExpr:
		id, isIdent := fn.X.(*ast.Ident)
		if !isIdent || id.Name == "" || fn.Sel == nil || fn.Sel.Name == "" {
			return "", "", false
		}
		return id.Name, fn.Sel.Name, true
	}
	return "", "", false
}
