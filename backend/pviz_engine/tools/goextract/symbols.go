// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/symbols.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"strings"
)

func snip(s string) string {
	s = strings.TrimSpace(s)
	if len(s) > 200 {
		return s[:200]
	}
	return s
}

func isExported(name string) bool {
	if name == "" {
		return false
	}
	c := name[0]
	return c >= 'A' && c <= 'Z'
}

func posLineCol(fset *token.FileSet, p token.Pos) (int, int) {
	if !p.IsValid() {
		return 0, 0
	}
	pp := fset.Position(p)
	return pp.Line, pp.Column
}

func docText(cg *ast.CommentGroup) string {
	if cg == nil {
		return ""
	}
	txt := strings.TrimSpace(cg.Text())
	if txt == "" {
		return ""
	}
	if len(txt) > 2000 {
		txt = txt[:2000]
	}
	return txt
}

func extractImports(fset *token.FileSet, file *ast.File) []ImportRec {
	if file == nil {
		return nil
	}
	out := make([]ImportRec, 0, len(file.Imports))
	for _, imp := range file.Imports {
		path := strings.Trim(imp.Path.Value, "\"`")
		name := ""
		if imp.Name != nil {
			name = imp.Name.Name
		}
		ln, col := posLineCol(fset, imp.Pos())
		out = append(out, ImportRec{Path: path, Name: name, Line: ln, Col: col})
	}
	return out
}

func receiverTypeName(expr ast.Expr) (name string, isPtr bool) {
	switch t := expr.(type) {
	case *ast.Ident:
		return t.Name, false
	case *ast.StarExpr:
		n, _ := receiverTypeName(t.X)
		return n, true
	case *ast.IndexExpr:
		n, ptr := receiverTypeName(t.X)
		return n, ptr
	case *ast.IndexListExpr:
		n, ptr := receiverTypeName(t.X)
		return n, ptr
	case *ast.SelectorExpr:
		if t.Sel != nil {
			return t.Sel.Name, false
		}
	}
	return "", false
}

func typeKindFromSpec(ts *ast.TypeSpec) string {
	switch ts.Type.(type) {
	case *ast.StructType:
		return "struct"
	case *ast.InterfaceType:
		return "interface"
	default:
		if ts.Assign.IsValid() {
			return "alias"
		}
		return "other"
	}
}

func extractSymbols(fset *token.FileSet, file *ast.File, includeDocs bool) (symbols []SymbolRec, classes []string, functions []string, globals []string, exports []string) {
	if file == nil {
		return nil, nil, nil, nil, nil
	}

	classSet := map[string]struct{}{}
	funcSet := map[string]struct{}{}
	globSet := map[string]struct{}{}
	expSet := map[string]struct{}{}

	addExport := func(n string) {
		if isExported(n) {
			expSet[n] = struct{}{}
		}
	}

	addSym := func(sr SymbolRec) {
		symbols = append(symbols, sr)
		if sr.Exported {
			expSet[sr.Name] = struct{}{}
		}
	}

	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.GenDecl:
			switch d.Tok {
			case token.TYPE:
				for _, sp := range d.Specs {
					ts, ok := sp.(*ast.TypeSpec)
					if !ok || ts.Name == nil {
						continue
					}
					nm := ts.Name.Name
					classSet[nm] = struct{}{}
					addExport(nm)

					ln, col := posLineCol(fset, ts.Pos())
					sr := SymbolRec{
						Name:     nm,
						Kind:     "type",
						Exported: isExported(nm),
						Line:     ln,
						Col:      col,
						TypeKind: typeKindFromSpec(ts),
					}
					if includeDocs {
						if txt := docText(ts.Doc); txt != "" {
							sr.Doc = txt
						} else if txt := docText(d.Doc); txt != "" {
							sr.Doc = txt
						}
					}
					addSym(sr)
				}

			case token.VAR, token.CONST:
				kind := "var"
				if d.Tok == token.CONST {
					kind = "const"
				}
				for _, sp := range d.Specs {
					vs, ok := sp.(*ast.ValueSpec)
					if !ok {
						continue
					}
					for _, id := range vs.Names {
						if id == nil {
							continue
						}
						nm := id.Name
						if nm == "_" || nm == "" {
							continue
						}
						globSet[nm] = struct{}{}
						addExport(nm)

						ln, col := posLineCol(fset, id.Pos())
						sr := SymbolRec{
							Name:     nm,
							Kind:     kind,
							Exported: isExported(nm),
							Line:     ln,
							Col:      col,
						}
						if includeDocs {
							if txt := docText(vs.Doc); txt != "" {
								sr.Doc = txt
							} else if txt := docText(d.Doc); txt != "" {
								sr.Doc = txt
							}
						}
						addSym(sr)
					}
				}
			}

		case *ast.FuncDecl:
			if d.Name == nil {
				continue
			}
			nm := d.Name.Name
			ln, col := posLineCol(fset, d.Pos())

			if d.Recv != nil && len(d.Recv.List) > 0 {
				rt, ptr := receiverTypeName(d.Recv.List[0].Type)
				q := nm
				if rt != "" {
					if ptr {
						q = "(*" + rt + ")." + nm
					} else {
						q = "(" + rt + ")." + nm
					}
				}
				funcSet[q] = struct{}{}
				addExport(nm)

				sr := SymbolRec{
					Name:     nm,
					Kind:     "method",
					Exported: isExported(nm),
					Line:     ln,
					Col:      col,
					Recv:     rt,
					RecvPtr:  ptr,
				}
				if includeDocs {
					if txt := docText(d.Doc); txt != "" {
						sr.Doc = txt
					}
				}
				addSym(sr)
			} else {
				funcSet[nm] = struct{}{}
				addExport(nm)

				sr := SymbolRec{
					Name:     nm,
					Kind:     "func",
					Exported: isExported(nm),
					Line:     ln,
					Col:      col,
				}
				if includeDocs {
					if txt := docText(d.Doc); txt != "" {
						sr.Doc = txt
					}
				}
				addSym(sr)
			}
		}
	}

	// init()
	if _, ok := funcSet["init"]; ok {
		globSet["init"] = struct{}{}
	}

	classes = keysSorted(classSet)
	functions = keysSorted(funcSet)
	globals = keysSorted(globSet)
	exports = keysSorted(expSet)
	return
}
