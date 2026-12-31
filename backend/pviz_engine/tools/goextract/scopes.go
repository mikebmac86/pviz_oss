// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/scopes.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"strconv"
)

// closurePaths assigns every function literal nested (at any depth) in one
// named function body its synthetic closure identity (PVIZ-045, PASS-58): a
// "."-joined path of `<closure#N>` segments, N being the literal's 1-based
// source-order ordinal among the literals directly nested in the same body
// (the named function's, or an enclosing literal's). `<`/`#` cannot occur
// in a Go identifier, so a path never collides with a declared name; it is
// a pure function of the body's syntax, so it is deterministic and both
// extractCallEvidence and extractReceiverBinds share it as a join key.
func closurePaths(body *ast.BlockStmt) map[*ast.FuncLit]string {
	if body == nil {
		return map[*ast.FuncLit]string{}
	}
	return closurePathsIn(body)
}

// closurePathsIn is closurePaths over several sibling nodes sharing one
// top-level ordinal sequence (in the given order).
func closurePathsIn(nodes ...ast.Node) map[*ast.FuncLit]string {
	out := map[*ast.FuncLit]string{}
	var visit func(n ast.Node, prefix string, ordinal *int)
	visit = func(n ast.Node, prefix string, ordinal *int) {
		ast.Inspect(n, func(m ast.Node) bool {
			lit, ok := m.(*ast.FuncLit)
			if !ok {
				return true
			}
			*ordinal++
			path := "<closure#" + strconv.Itoa(*ordinal) + ">"
			if prefix != "" {
				path = prefix + "." + path
			}
			out[lit] = path
			if lit.Body != nil {
				inner := 0
				visit(lit.Body, path, &inner)
			}
			return false
		})
	}
	top := 0
	for _, n := range nodes {
		if n != nil {
			visit(n, "", &top)
		}
	}
	return out
}

// funcTypeDeclares reports whether a function literal's own parameters or
// named results declare `name` (shadowing a captured name of that spelling).
func funcTypeDeclares(ft *ast.FuncType, name string) bool {
	if ft == nil || name == "" {
		return false
	}
	for _, fl := range []*ast.FieldList{ft.Params, ft.Results} {
		if fl == nil {
			continue
		}
		for _, field := range fl.List {
			for _, nm := range field.Names {
				if nm != nil && nm.Name == name {
					return true
				}
			}
		}
	}
	return false
}

// posRange is a half-open source range [from, to).
type posRange struct{ from, to token.Pos }

func inRanges(rs []posRange, p token.Pos) bool {
	for _, r := range rs {
		if p >= r.from && p < r.to {
			return true
		}
	}
	return false
}

// stmtDeclares reports whether one statement of a block declares `name` in
// that block: `:=` with name on the left (except in the method body's own
// top-level block, where `t, err := ...` reuses the receiver variable -- Go
// redeclares only within the same block, and the receiver belongs to the
// function body's block), or a `var`/`const`/`type` declaration of name.
func stmtDeclares(stmt ast.Stmt, name string, top bool) bool {
	for {
		ls, isLabeled := stmt.(*ast.LabeledStmt)
		if !isLabeled {
			break
		}
		stmt = ls.Stmt
	}
	switch s := stmt.(type) {
	case *ast.AssignStmt:
		if s.Tok != token.DEFINE || top {
			return false
		}
		for _, lhs := range s.Lhs {
			if identName(lhs) == name {
				return true
			}
		}
	case *ast.DeclStmt:
		gd, ok := s.Decl.(*ast.GenDecl)
		if !ok {
			return false
		}
		for _, spec := range gd.Specs {
			switch sp := spec.(type) {
			case *ast.ValueSpec:
				for _, nm := range sp.Names {
					if nm != nil && nm.Name == name {
						return true
					}
				}
			case *ast.TypeSpec:
				if sp.Name != nil && sp.Name.Name == name {
					return true
				}
			}
		}
	}
	return false
}

// receiverShadows returns the source ranges of a method body in which the
// identifier `name` does NOT denote the method's receiver (PVIZ-190): from
// the end of each redeclaring statement (`t := other()` / `var t T` in a
// nested block, an `if`/`for`/`switch` init, a `range` or type-switch
// variable, a `select` receive, a function literal's own parameter/result
// or any `:=` in a literal body) to the end of the declaring scope. A
// redeclaration's own right-hand side still sees the receiver, as in Go.
func receiverShadows(body *ast.BlockStmt, name string) []posRange {
	var out []posRange
	if body == nil || name == "" || name == "_" {
		return out
	}
	scan := func(stmts []ast.Stmt, end token.Pos, top bool) {
		for _, st := range stmts {
			if stmtDeclares(st, name, top) {
				out = append(out, posRange{st.End(), end})
			}
		}
	}
	initDeclares := func(init ast.Stmt) bool { return init != nil && stmtDeclares(init, name, false) }
	ast.Inspect(body, func(n ast.Node) bool {
		switch s := n.(type) {
		case *ast.BlockStmt:
			scan(s.List, s.End(), s == body)
		case *ast.CaseClause:
			scan(s.Body, s.End(), false)
		case *ast.CommClause:
			if s.Comm != nil && stmtDeclares(s.Comm, name, false) {
				out = append(out, posRange{s.Comm.End(), s.End()})
			}
			scan(s.Body, s.End(), false)
		case *ast.IfStmt:
			if initDeclares(s.Init) {
				out = append(out, posRange{s.Init.End(), s.End()})
			}
		case *ast.ForStmt:
			if initDeclares(s.Init) {
				out = append(out, posRange{s.Init.End(), s.End()})
			}
		case *ast.SwitchStmt:
			if initDeclares(s.Init) {
				out = append(out, posRange{s.Init.End(), s.End()})
			}
		case *ast.TypeSwitchStmt:
			if initDeclares(s.Init) {
				out = append(out, posRange{s.Init.End(), s.End()})
			}
			if s.Assign != nil && stmtDeclares(s.Assign, name, false) {
				out = append(out, posRange{s.Assign.End(), s.End()})
			}
		case *ast.RangeStmt:
			if s.Tok == token.DEFINE && (identName(s.Key) == name || identName(s.Value) == name) {
				out = append(out, posRange{s.X.End(), s.End()})
			}
		case *ast.FuncLit:
			if s.Body != nil && funcTypeDeclares(s.Type, name) {
				out = append(out, posRange{s.Body.Pos(), s.Body.End()})
			}
		}
		return true
	})
	return out
}
