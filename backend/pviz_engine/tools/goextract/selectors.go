// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/selectors.go: part of package main (see main.go).
package main

import (
	"fmt"
	"go/ast"
	"go/token"
	"sort"
)

// baseSelector unwraps common type-expression wrappers (pointer, slice/array,
// map value, ellipsis/variadic) to find an underlying *ast.SelectorExpr with
// an identifier qualifier (e.g. `*pkg.Type`, `[]pkg.Type`, `map[string]pkg.Type`).
// Returns nil if the base expression is not a package-qualified selector
// (e.g. plain local identifiers, which carry no cross-package signal).
func baseSelector(expr ast.Expr) *ast.SelectorExpr {
	for {
		switch t := expr.(type) {
		case *ast.StarExpr:
			expr = t.X
		case *ast.ArrayType:
			expr = t.Elt
		case *ast.Ellipsis:
			expr = t.Elt
		case *ast.MapType:
			expr = t.Value
		case *ast.SelectorExpr:
			if id, ok := t.X.(*ast.Ident); ok {
				return &ast.SelectorExpr{X: id, Sel: t.Sel}
			}
			return nil
		default:
			return nil
		}
	}
}

func addSelectorRef(fset *token.FileSet, out *[]SelectorRef, sel *ast.SelectorExpr, seen map[string]struct{}) {
	if sel == nil || sel.Sel == nil {
		return
	}
	id, ok := sel.X.(*ast.Ident)
	if !ok || id.Name == "" || sel.Sel.Name == "" {
		return
	}
	ln, _ := posLineCol(fset, sel.Pos())
	key := fmt.Sprintf("%s.%s@%d", id.Name, sel.Sel.Name, ln)
	if _, dup := seen[key]; dup {
		return
	}
	seen[key] = struct{}{}
	*out = append(*out, SelectorRef{Qualifier: id.Name, Name: sel.Sel.Name, Line: ln})
}

// extractSelectorEvidence walks function signatures, struct fields, call
// expressions, and composite literals for package-qualified (`pkg.Name`)
// references. Unqualified references are intentionally skipped: Go's
// canonical node granularity here is per-package, so an unqualified
// reference always targets the same package and is not graph-level
// evidence (see SelectorRef).
func extractSelectorEvidence(fset *token.FileSet, file *ast.File) (calls, constructs, typeRefs, embeds []SelectorRef) {
	seenCalls := map[string]struct{}{}
	seenConstructs := map[string]struct{}{}
	seenTypeRefs := map[string]struct{}{}
	seenEmbeds := map[string]struct{}{}

	visitFieldList := func(fl *ast.FieldList) {
		if fl == nil {
			return
		}
		for _, f := range fl.List {
			if sel := baseSelector(f.Type); sel != nil {
				addSelectorRef(fset, &typeRefs, sel, seenTypeRefs)
			}
		}
	}

	ast.Inspect(file, func(n ast.Node) bool {
		switch node := n.(type) {
		case *ast.StructType:
			if node.Fields != nil {
				for _, f := range node.Fields.List {
					sel := baseSelector(f.Type)
					if sel == nil {
						continue
					}
					if len(f.Names) == 0 {
						// Anonymous field: struct embedding.
						addSelectorRef(fset, &embeds, sel, seenEmbeds)
					} else {
						addSelectorRef(fset, &typeRefs, sel, seenTypeRefs)
					}
				}
			}

		case *ast.FuncType:
			visitFieldList(node.Params)
			visitFieldList(node.Results)

		case *ast.CallExpr:
			if sel, ok := node.Fun.(*ast.SelectorExpr); ok {
				addSelectorRef(fset, &calls, sel, seenCalls)
			} else if id, ok := node.Fun.(*ast.Ident); ok && id.Name == "new" && len(node.Args) == 1 {
				if sel := baseSelector(node.Args[0]); sel != nil {
					addSelectorRef(fset, &constructs, sel, seenConstructs)
				}
			}

		case *ast.CompositeLit:
			if sel := baseSelector(node.Type); sel != nil {
				addSelectorRef(fset, &constructs, sel, seenConstructs)
			}
		}
		return true
	})

	sortSelectorRefs(calls)
	sortSelectorRefs(constructs)
	sortSelectorRefs(typeRefs)
	sortSelectorRefs(embeds)

	return calls, constructs, typeRefs, embeds
}

// extractEmbedsAndInterfaceMethods is PVIZ-063's entry point: walks every
// top-level `type` declaration once, emitting
//   - one EmbedLocalRef per anonymous struct field whose type is a bare
//     (same-package) identifier or pointer-to-identifier -- the exact
//     structural shape of Go struct embedding that baseSelector-based
//     RefsEmbed cannot see (it only looks at package-qualified types);
//   - one InterfaceMethodRef per method directly declared in an
//     interface's own method set.
//
// Both are purely syntactic, name-based-guess-free facts: "this struct has
// an anonymous field of type X" and "this interface declares method M" are
// true regardless of whether X/the interface itself is ever referenced
// elsewhere. Resolving the embedding's methods-promoted and the interface's
// implementors is left to the Python-side ownership join (which already
// owns all cross-type/cross-file resolution for every other language).
func extractEmbedsAndInterfaceMethods(fset *token.FileSet, file *ast.File) (embeds []EmbedLocalRef, ifaceMethods []InterfaceMethodRef) {
	if file == nil {
		return nil, nil
	}
	for _, decl := range file.Decls {
		gd, ok := decl.(*ast.GenDecl)
		if !ok || gd.Tok != token.TYPE {
			continue
		}
		for _, spec := range gd.Specs {
			ts, ok := spec.(*ast.TypeSpec)
			if !ok || ts.Name == nil || ts.Name.Name == "" {
				continue
			}
			ownerName := ts.Name.Name

			switch t := ts.Type.(type) {
			case *ast.StructType:
				if t.Fields == nil {
					continue
				}
				for _, f := range t.Fields.List {
					if len(f.Names) != 0 {
						continue // named field, not an embedding
					}
					fieldType := f.Type
					isPointer := false
					if star, isStar := fieldType.(*ast.StarExpr); isStar {
						fieldType = star.X
						isPointer = true
					}
					id, isIdent := fieldType.(*ast.Ident)
					if !isIdent || id.Name == "" {
						continue // selector-qualified (pkg.Type) -- see RefsEmbed instead
					}
					ln, _ := posLineCol(fset, f.Pos())
					embeds = append(embeds, EmbedLocalRef{
						Owner: ownerName, ParentSimple: id.Name, IsPointer: isPointer, Line: ln,
					})
				}

			case *ast.InterfaceType:
				if t.Methods == nil {
					continue
				}
				for _, m := range t.Methods.List {
					if len(m.Names) == 0 {
						continue // embedded interface, not a direct method decl
					}
					if _, isFunc := m.Type.(*ast.FuncType); !isFunc {
						continue
					}
					for _, nm := range m.Names {
						if nm == nil || nm.Name == "" {
							continue
						}
						ln, _ := posLineCol(fset, nm.Pos())
						ifaceMethods = append(ifaceMethods, InterfaceMethodRef{
							Interface: ownerName, Method: nm.Name, Line: ln,
						})
					}
				}
			}
		}
	}
	sort.Slice(embeds, func(i, j int) bool {
		if embeds[i].Owner != embeds[j].Owner {
			return embeds[i].Owner < embeds[j].Owner
		}
		return embeds[i].ParentSimple < embeds[j].ParentSimple
	})
	sort.Slice(ifaceMethods, func(i, j int) bool {
		if ifaceMethods[i].Interface != ifaceMethods[j].Interface {
			return ifaceMethods[i].Interface < ifaceMethods[j].Interface
		}
		return ifaceMethods[i].Method < ifaceMethods[j].Method
	})
	return embeds, ifaceMethods
}

// ---------------------------------------------------------------------------
// PVIZ-077 (PASS-31): Go interface-satisfaction evidence.
//
// Go interface satisfaction is structural, so proving "T satisfies I" needs
// more than method NAMES: it needs each method's signature, each interface's
// embedded-interface/type-term structure, each struct's field names (a field
// at a shallower depth shadows a promoted method), and each method's
// receiver kind (value vs pointer). The records below expose exactly those
// syntactic facts. They never resolve identities themselves -- every named
// type inside a signature is rendered as a `{Name}` / `{qualifier.Name}`
// token and resolved to a package-qualified identity by the Python side
// (analyzer/go/go_interface_satisfaction.py), which owns package/import
// identity for every other Go fact as well.
// ---------------------------------------------------------------------------
