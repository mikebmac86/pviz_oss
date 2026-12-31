// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/producers.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"sort"
)

type producerLocalBinding struct {
	qualifier  string
	typeSimple string
	isPointer  bool
}

// producerAllPathsTerminate is the same bounded, syntactic "does every
// reachable path end in an explicit return" check used by the Java/Kotlin/
// Python producer resolvers -- a function this cannot prove true for never
// becomes producer evidence (no implicit fall-through / zero-value return
// guessing).
func producerAllPathsTerminate(stmts []ast.Stmt) bool {
	if len(stmts) == 0 {
		return false
	}
	last := stmts[len(stmts)-1]
	switch s := last.(type) {
	case *ast.ReturnStmt:
		return true
	case *ast.IfStmt:
		if s.Else == nil {
			return false
		}
		thenOk := producerAllPathsTerminate(s.Body.List)
		var elseOk bool
		switch e := s.Else.(type) {
		case *ast.BlockStmt:
			elseOk = producerAllPathsTerminate(e.List)
		case *ast.IfStmt:
			elseOk = producerAllPathsTerminate([]ast.Stmt{e})
		}
		return thenOk && elseOk
	case *ast.BlockStmt:
		return producerAllPathsTerminate(s.List)
	default:
		return false
	}
}

// extractProducerHints walks every top-level func/method declaration's
// (non-nested) body for PVIZ-067 (PASS-19) factory/producer evidence. See
// ProducerHint's doc comment for the exact (bounded, agree-or-drop)
// classification rule.
func extractProducerHints(file *ast.File) []ProducerHint {
	var out []ProducerHint

	for _, decl := range file.Decls {
		fd, ok := decl.(*ast.FuncDecl)
		if !ok || fd.Name == nil || fd.Body == nil {
			continue
		}

		if !producerAllPathsTerminate(fd.Body.List) {
			continue
		}

		genericNames := map[string]struct{}{}
		if fd.Type != nil && fd.Type.TypeParams != nil {
			for _, field := range fd.Type.TypeParams.List {
				for _, n := range field.Names {
					genericNames[n.Name] = struct{}{}
				}
			}
		}
		// PVIZ-234 (PASS-91): a type declared inside the function is not the
		// package-level type of that name either.
		ast.Inspect(fd.Body, func(n ast.Node) bool {
			if ts, isType := n.(*ast.TypeSpec); isType && ts.Name != nil {
				genericNames[ts.Name.Name] = struct{}{}
			}
			return true
		})

		recvType := ""
		if fd.Recv != nil && len(fd.Recv.List) > 0 {
			recvType, _ = receiverTypeName(fd.Recv.List[0].Type)
		}

		// Local bindings `name := Type{...}` / `name := &Type{...}` /
		// `var name = Type{...}`, scoped to this function's own body only
		// (ast.Inspect does not stop at nested FuncLit boundaries, so we
		// explicitly skip any assignment whose nearest enclosing function
		// literal is not this declaration).
		localBound := map[string]producerLocalBinding{}
		disqualified := map[string]struct{}{}

		var recordBinding func(name string, rhs ast.Expr)
		recordBinding = func(name string, rhs ast.Expr) {
			if name == "" || name == "_" {
				return
			}
			if _, already := disqualified[name]; already {
				return
			}
			qualifier, typeSimple, isPointer, ok := compositeLitType(rhs)
			if !ok {
				disqualified[name] = struct{}{}
				delete(localBound, name)
				return
			}
			if _, exists := localBound[name]; exists {
				disqualified[name] = struct{}{}
				delete(localBound, name)
				return
			}
			localBound[name] = producerLocalBinding{qualifier: qualifier, typeSimple: typeSimple, isPointer: isPointer}
		}

		var markReassigned func(name string)
		markReassigned = func(name string) {
			disqualified[name] = struct{}{}
			delete(localBound, name)
		}

		var walkLocal func(n ast.Node) bool
		walkLocal = func(n ast.Node) bool {
			switch s := n.(type) {
			case *ast.FuncLit:
				return false // independent closure scope -- never descend.
			case *ast.AssignStmt:
				if len(s.Lhs) == 1 && len(s.Rhs) == 1 {
					if id, isIdent := s.Lhs[0].(*ast.Ident); isIdent {
						if s.Tok == token.DEFINE {
							recordBinding(id.Name, s.Rhs[0])
						} else {
							markReassigned(id.Name)
						}
					}
				} else {
					for _, lhs := range s.Lhs {
						if id, isIdent := lhs.(*ast.Ident); isIdent {
							markReassigned(id.Name)
						}
					}
				}
			case *ast.DeclStmt:
				if gd, isGen := s.Decl.(*ast.GenDecl); isGen && gd.Tok == token.VAR {
					for _, spec := range gd.Specs {
						vs, isVal := spec.(*ast.ValueSpec)
						if !isVal {
							continue
						}
						if len(vs.Names) == 1 && len(vs.Values) == 1 {
							recordBinding(vs.Names[0].Name, vs.Values[0])
						} else {
							for _, vsName := range vs.Names {
								markReassigned(vsName.Name)
							}
						}
					}
				}
			}
			return true
		}
		ast.Inspect(fd.Body, walkLocal)

		// Return statements belonging directly to this function (never
		// descending into a nested FuncLit's own control flow).
		var returns []*ast.ReturnStmt
		var walkReturns func(n ast.Node) bool
		walkReturns = func(n ast.Node) bool {
			if _, isLit := n.(*ast.FuncLit); isLit {
				return false
			}
			if rs, isReturn := n.(*ast.ReturnStmt); isReturn {
				returns = append(returns, rs)
			}
			return true
		}
		ast.Inspect(fd.Body, walkReturns)
		if len(returns) == 0 {
			continue
		}

		var agreed *producerLocalBinding
		firstIsDirect := false
		agreementFailed := false
		for i, rs := range returns {
			if len(rs.Results) != 1 {
				agreementFailed = true
				break
			}
			expr := rs.Results[0]
			var binding producerLocalBinding
			var isDirect bool
			if qualifier, typeSimple, isPointer, ok := compositeLitType(expr); ok {
				binding = producerLocalBinding{qualifier: qualifier, typeSimple: typeSimple, isPointer: isPointer}
				isDirect = true
			} else if id, isIdent := expr.(*ast.Ident); isIdent {
				if _, bad := disqualified[id.Name]; bad {
					agreementFailed = true
					break
				}
				lb, found := localBound[id.Name]
				if !found {
					agreementFailed = true
					break
				}
				binding = lb
				isDirect = false
			} else {
				agreementFailed = true
				break
			}
			if _, isGeneric := genericNames[binding.typeSimple]; isGeneric {
				agreementFailed = true
				break
			}
			if agreed == nil {
				agreed = &binding
			} else if *agreed != binding {
				agreementFailed = true
				break
			}
			if i == 0 {
				firstIsDirect = isDirect
			}
		}
		if agreementFailed || agreed == nil {
			continue
		}

		evidenceKind := "direct_return"
		if len(returns) > 1 {
			evidenceKind = "branch_agreement"
		} else if !firstIsDirect {
			evidenceKind = "local_constructed_return"
		}

		out = append(out, ProducerHint{
			FuncName:     fd.Name.Name,
			Recv:         recvType,
			TypeSimple:   agreed.typeSimple,
			Qualifier:    agreed.qualifier,
			IsPointer:    agreed.isPointer,
			EvidenceKind: evidenceKind,
		})
	}

	sort.Slice(out, func(i, j int) bool {
		if out[i].Recv != out[j].Recv {
			return out[i].Recv < out[j].Recv
		}
		return out[i].FuncName < out[j].FuncName
	})
	return out
}
