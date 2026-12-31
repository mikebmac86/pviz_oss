// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/walk.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
)

// walkGoBinds threads a local receiver-binding environment through one
// statement list in source order (PVIZ-071 section 10/11's bounded local
// binding model, implemented natively over go/ast since Go has real block
// structure here -- see ReceiverBindRef's doc comment for the exact rules).
func walkGoBinds(stmts []ast.Stmt, env map[string]goBinding, ctx *goWalkCtx) {
	for _, stmt := range stmts {
		walkGoStmt(stmt, env, ctx)
	}
}

// walkGoBlock walks a nested block in its own scope: bindings of names the
// block declares never leak into env; reassignments of outer names do.
func walkGoBlock(stmts []ast.Stmt, env map[string]goBinding, ctx *goWalkCtx) {
	inner := cloneGoEnv(env)
	walkGoBinds(stmts, inner, ctx)
	restoreScope(env, inner, declaredNamesIn(stmts))
	replaceGoEnv(env, inner)
}

func walkGoStmt(stmt ast.Stmt, env map[string]goBinding, ctx *goWalkCtx) {
	switch s := stmt.(type) {
	case *ast.AssignStmt:
		// Evaluate every receiver call of the statement (RHS values and LHS
		// index/selector operands) against the PRE-assignment env first
		// (evaluate-then-assign).
		for _, rhs := range s.Rhs {
			emitReceiverCallsIn(rhs, env, ctx)
		}
		for _, lhs := range s.Lhs {
			if _, isIdent := lhs.(*ast.Ident); !isIdent {
				emitReceiverCallsIn(lhs, env, ctx)
			}
		}
		if s.Tok != token.DEFINE && s.Tok != token.ASSIGN {
			// `x += v` etc.: neither the static type nor (for any type that
			// can carry methods through arithmetic) the binding changes.
			return
		}
		if len(s.Lhs) == 1 && len(s.Rhs) == 1 {
			lhsIdent, isIdent := s.Lhs[0].(*ast.Ident)
			if !isIdent || lhsIdent.Name == "" || lhsIdent.Name == "_" {
				return
			}
			nb, ok := bindingFromValue(s.Rhs[0], env, ctx)
			if s.Tok == token.DEFINE {
				if ok && nb.kind == "typed" && !nb.hasStatic {
					// `x := T{...}`: the composite literal type is also the
					// new variable's static type.
					nb = nb.withStatic(nb.declQualifier, nb.declTypeSimple)
				}
				if ok {
					env[lhsIdent.Name] = nb
				} else {
					delete(env, lhsIdent.Name)
				}
				return
			}
			// Plain `x = v`: the variable keeps its static declared type.
			old, hadOld := env[lhsIdent.Name]
			if ab, keep := assignedBinding(nb, ok, old, hadOld); keep {
				env[lhsIdent.Name] = ab
			} else {
				delete(env, lhsIdent.Name)
			}
			return
		}
		// Multi-value assignment (PVIZ-200, PASS-72): `a, b := F()` binds
		// each position to "result i of n" of F (typed only from F's
		// declared results), the comma-ok forms bind their value, and a
		// parallel `a, b := x, y` binds each pair (all right-hand sides
		// evaluated before any store). Anything else clears the binding; a
		// plain `=` keeps a variable's static type.
		type posBinding = struct {
			b  goBinding
			ok bool
		}
		var pos []posBinding
		if len(s.Rhs) == 1 {
			pos = multiValueBindings(s.Rhs[0], len(s.Lhs), env, ctx)
		} else if len(s.Rhs) == len(s.Lhs) {
			pos = make([]posBinding, len(s.Lhs))
			for i, r := range s.Rhs {
				pos[i].b, pos[i].ok = bindingFromValue(r, env, ctx)
			}
		} else {
			pos = make([]posBinding, len(s.Lhs))
		}
		updates := map[string]posBinding{}
		for i, lhs := range s.Lhs {
			id, isIdent := lhs.(*ast.Ident)
			if !isIdent || id.Name == "" || id.Name == "_" {
				continue
			}
			nb, ok := pos[i].b, pos[i].ok
			old, had := env[id.Name]
			if s.Tok == token.DEFINE {
				if ok && nb.kind == "typed" && !nb.hasStatic {
					nb = nb.withStatic(nb.declQualifier, nb.declTypeSimple)
				}
				updates[id.Name] = posBinding{nb, ok}
				continue
			}
			ab, keep := assignedBinding(nb, ok, old, had)
			updates[id.Name] = posBinding{ab, keep}
		}
		for name, u := range updates {
			if u.ok {
				env[name] = u.b
			} else {
				delete(env, name)
			}
		}

	case *ast.DeclStmt:
		gd, ok := s.Decl.(*ast.GenDecl)
		if !ok {
			return
		}
		for _, spec := range gd.Specs {
			if ts, isType := spec.(*ast.TypeSpec); isType {
				declareLocalType(ts, env, ctx) // PVIZ-234
				continue
			}
			vs, ok := spec.(*ast.ValueSpec)
			if !ok {
				continue
			}
			for _, v := range vs.Values {
				emitReceiverCallsIn(v, env, ctx)
			}
			sq, st, hasDecl := "", "", false
			var declContainer, declOther goBinding
			hasContainer, hasOther := false, false
			if vs.Type != nil {
				// PVIZ-234: the declared type in scope -- a local type or a
				// func type is a static chain (hasOther), a type parameter
				// none.
				if db, ok := typeBindingOf(vs.Type, env); ok && db.kind == "typed" {
					sq, st, hasDecl = db.declQualifier, db.declTypeSimple, true
				} else if ok {
					declOther, hasOther = db, true
				} else if fb, ok := funcTypeBinding(vs.Type, env); ok {
					declOther, hasOther = fb, true
				}
				if !hasDecl && !hasOther {
					declContainer, hasContainer = containerTypeOf(vs.Type, env)
				}
			}
			// `var a, b = f()` (one multi-value call): PVIZ-200 binds
			// "result i of n" like the assignment form.
			perNameValues := len(vs.Values) == len(vs.Names)
			var multi []struct {
				b  goBinding
				ok bool
			}
			if len(vs.Values) == 1 && len(vs.Names) >= 2 {
				multi = multiValueBindings(vs.Values[0], len(vs.Names), env, ctx)
			}
			pending := map[string]goBinding{}
			for i, nameIdent := range vs.Names {
				if nameIdent.Name == "" || nameIdent.Name == "_" {
					continue
				}
				nb, bound := goBinding{}, false
				if perNameValues {
					nb, bound = bindingFromValue(vs.Values[i], env, ctx)
				} else if multi != nil {
					nb, bound = multi[i].b, multi[i].ok
				}
				if hasContainer {
					nb, bound = declContainer, true
				} else if hasOther {
					nb, bound = declOther, true // the variable's static type
				} else if bound && nb.kind == "container" && vs.Type != nil {
					bound = false // declared non-container type (named)
				}
				if hasDecl {
					// PVIZ-042 / PVIZ-103: the explicit declared type is the
					// variable's static type; with no established dynamic
					// binding (including `var s *Store` with no initializer)
					// it is the binding itself.
					if bound {
						nb = nb.withStatic(sq, st)
					} else {
						nb = goBinding{kind: "typed", declQualifier: sq, declTypeSimple: st}.withStatic(sq, st)
						bound = true
					}
				}
				if bound {
					pending[nameIdent.Name] = nb
				} else {
					pending[nameIdent.Name] = goBinding{kind: "-"}
				}
			}
			// Initializers are evaluated before any of the names is bound.
			for name, nb := range pending {
				if nb.kind == "-" {
					delete(env, name)
				} else {
					env[name] = nb
				}
			}
		}

	case *ast.ExprStmt:
		emitReceiverCallsIn(s.X, env, ctx)

	case *ast.ReturnStmt:
		for _, r := range s.Results {
			emitReceiverCallsIn(r, env, ctx)
		}

	case *ast.IncDecStmt:
		emitReceiverCallsIn(s.X, env, ctx)

	case *ast.SendStmt:
		emitReceiverCallsIn(s.Chan, env, ctx)
		emitReceiverCallsIn(s.Value, env, ctx)

	case *ast.GoStmt:
		// The function value, receiver and arguments are evaluated now.
		emitReceiverCallsIn(s.Call, env, ctx)

	case *ast.DeferStmt:
		emitReceiverCallsIn(s.Call, env, ctx)

	case *ast.LabeledStmt:
		walkGoStmt(s.Stmt, env, ctx)

	case *ast.BlockStmt:
		walkGoBlock(s.List, env, ctx)

	case *ast.IfStmt:
		// `if init; cond { ... } else { ... }`: init and cond run once,
		// in the if statement's own scope.
		ifEnv := cloneGoEnv(env)
		if s.Init != nil {
			walkGoStmt(s.Init, ifEnv, ctx)
		}
		emitReceiverCallsIn(s.Cond, ifEnv, ctx)
		thenEnv := cloneGoEnv(ifEnv)
		walkGoBlock(s.Body.List, thenEnv, ctx)
		elseEnv := cloneGoEnv(ifEnv)
		if s.Else != nil {
			walkGoStmt(s.Else, elseEnv, ctx)
		}
		// Agree-or-drop merge: a variable keeps its post-if binding only
		// if both arms end up agreeing on the exact same binding.
		merged := map[string]goBinding{}
		for k, tb := range thenEnv {
			eb, eOk := elseEnv[k]
			if m, keep := mergeBinding(tb, true, eb, eOk); keep {
				merged[k] = m
			}
		}
		if s.Init != nil {
			restoreScope(env, merged, declaredNamesIn([]ast.Stmt{s.Init}))
		}
		replaceGoEnv(env, merged)

	case *ast.ForStmt:
		forEnv := cloneGoEnv(env)
		if s.Init != nil {
			walkGoStmt(s.Init, forEnv, ctx)
		}
		// Cond, body and post run repeatedly: inside the loop only bindings
		// of names the loop never rebinds are valid (no repeated-iteration
		// aliasing is modeled).
		assigned := assignedNamesIn(s.Body, s.Post)
		stable := cloneGoEnv(forEnv)
		weakenToStatic(stable, assigned)
		emitReceiverCallsIn(s.Cond, stable, ctx)
		if s.Body != nil {
			walkGoBlock(s.Body.List, cloneGoEnv(stable), ctx)
		}
		if s.Post != nil {
			walkGoStmt(s.Post, cloneGoEnv(stable), ctx)
		}
		weakenToStatic(forEnv, assigned)
		if s.Init != nil {
			restoreScope(env, forEnv, declaredNamesIn([]ast.Stmt{s.Init}))
		}
		replaceGoEnv(env, forEnv)

	case *ast.RangeStmt:
		// The range expression is evaluated once, before the loop.
		emitReceiverCallsIn(s.X, env, ctx)
		assigned := assignedNamesIn(s.Body)
		stable := cloneGoEnv(env)
		weakenToStatic(stable, assigned)
		for _, kv := range []string{identName(s.Key), identName(s.Value)} {
			if kv == "" {
				continue
			}
			if s.Tok == token.DEFINE {
				// A new per-iteration variable of the element type: bound
				// (PVIZ-200) only to the exact static key/element type of
				// a known container; the outer name is untouched.
				if eb, ok := rangeVarBinding(s, kv == identName(s.Key), env, ctx); ok {
					stable[kv] = eb
				} else {
					delete(stable, kv)
				}
			} else {
				assigned[kv] = true
				weakenToStatic(stable, map[string]bool{kv: true})
			}
		}
		if s.Body != nil {
			walkGoBlock(s.Body.List, stable, ctx)
		}
		weakenToStatic(env, assigned)

	case *ast.SwitchStmt:
		swEnv := cloneGoEnv(env)
		if s.Init != nil {
			walkGoStmt(s.Init, swEnv, ctx)
		}
		emitReceiverCallsIn(s.Tag, swEnv, ctx)
		var ends []map[string]goBinding
		hasDefault := false
		for _, c := range s.Body.List {
			cc, ok := c.(*ast.CaseClause)
			if !ok {
				continue
			}
			if cc.List == nil {
				hasDefault = true
			}
			for _, e := range cc.List {
				emitReceiverCallsIn(e, swEnv, ctx)
			}
			clauseEnv := cloneGoEnv(swEnv)
			walkGoBlock(cc.Body, clauseEnv, ctx)
			ends = append(ends, clauseEnv)
		}
		mergeClauses(env, swEnv, s.Init, ends, hasDefault)

	case *ast.TypeSwitchStmt:
		swEnv := cloneGoEnv(env)
		if s.Init != nil {
			walkGoStmt(s.Init, swEnv, ctx)
		}
		// `switch v := x.(type)`: v has a different type in every clause;
		// never bound. Only receiver calls inside x are evaluated here.
		bound := ""
		switch a := s.Assign.(type) {
		case *ast.AssignStmt:
			for _, r := range a.Rhs {
				emitReceiverCallsIn(r, swEnv, ctx)
			}
			if len(a.Lhs) == 1 {
				bound = identName(a.Lhs[0])
			}
		case *ast.ExprStmt:
			emitReceiverCallsIn(a.X, swEnv, ctx)
		}
		var ends []map[string]goBinding
		hasDefault := false
		for _, c := range s.Body.List {
			cc, ok := c.(*ast.CaseClause)
			if !ok {
				continue
			}
			if cc.List == nil {
				hasDefault = true
			}
			clauseEnv := cloneGoEnv(swEnv)
			if bound != "" {
				delete(clauseEnv, bound)
				// PVIZ-200: in a clause listing exactly one named type the
				// variable has exactly that type.
				if len(cc.List) == 1 && identName(cc.List[0]) != "nil" {
					// PVIZ-234: in scope (local type / type parameter).
					if tb, ok := typeBindingOf(cc.List[0], swEnv); ok {
						clauseEnv[bound] = tb
					}
				}
			}
			walkGoBlock(cc.Body, clauseEnv, ctx)
			if bound != "" {
				restoreScope(swEnv, clauseEnv, map[string]bool{bound: true})
			}
			ends = append(ends, clauseEnv)
		}
		mergeClauses(env, swEnv, s.Init, ends, hasDefault)

	case *ast.SelectStmt:
		var ends []map[string]goBinding
		for _, c := range s.Body.List {
			cc, ok := c.(*ast.CommClause)
			if !ok {
				continue
			}
			clauseEnv := cloneGoEnv(env)
			stmts := []ast.Stmt{}
			if cc.Comm != nil {
				stmts = append(stmts, cc.Comm)
			}
			stmts = append(stmts, cc.Body...)
			walkGoBlock(stmts, clauseEnv, ctx)
			ends = append(ends, clauseEnv)
		}
		// Exactly one clause runs (a select without default blocks until
		// one does), so every surviving binding must agree in all clauses.
		mergeClauses(env, env, nil, ends, true)
	}
}

// mergeClauses ends a switch/select: a binding survives only if every
// clause leaves it unchanged and identical (or, without a default clause,
// also identical to the no-clause-taken path); init-declared names are
// scoped to the statement.
func mergeClauses(env, stmtEnv map[string]goBinding, init ast.Stmt, ends []map[string]goBinding, hasDefault bool) {
	merged := cloneGoEnv(stmtEnv)
	if !hasDefault || len(ends) == 0 {
		ends = append(ends, stmtEnv)
	}
	dropChanged(merged, ends...)
	if init != nil {
		restoreScope(env, merged, declaredNamesIn([]ast.Stmt{init}))
	}
	replaceGoEnv(env, merged)
}

func identName(e ast.Expr) string {
	if id, ok := e.(*ast.Ident); ok && id.Name != "_" {
		return id.Name
	}
	return ""
}
