// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/generics.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"strconv"
	"strings"
)

// Recorded gap (explicit type arguments). A call written with its type arguments,
//
//	util.Map[int, string](xs, f)      Zero[string]()      NewBox[int](4)
//
// has an index expression as its function, not a name, and every reader of a call's function
// (`call.Fun.(type)`: call references, receiver bindings, producers) skipped it: the call was no call
// site at all and `b := NewBox[int](4)` bound nothing.
//
// normalizeGenericCalls rewrites the function of such a call to the instantiated name, once, right
// after parsing, so the call reads like its inferred form (`util.Map(xs, f)`).
//
// `f[i](x)` is also how an element of a slice or map of functions is called, and the two are the same
// syntax. A single index is taken for a type argument only when that is evident from the file:
//
//   - the index is written as a type: a predeclared type name, a type declared in this file, or a
//     composite type (`[]T`, `*T`, `map[K]V`, `chan T`, `func(..)`, `struct{..}`, `interface{..}`);
//   - or the indexed name is a generic function declared in this file;
//   - or the indexed name is `pkg.Name` on one of the file's imports and the index is a name
//     (a package-level table of functions called through an index is the rare reading).
//
// Several indices (`F[K, V](..)`) are always type arguments. A conversion to a generic type declared
// in this file (`Box[int](v)`) is left alone. Anything else stays as it was.
func normalizeGenericCalls(file *ast.File) {
	if file == nil {
		return
	}
	genericFuncs := map[string]bool{}
	localTypes := map[string]bool{}
	for _, d := range file.Decls {
		switch x := d.(type) {
		case *ast.FuncDecl:
			if x.Recv == nil && x.Name != nil && x.Type != nil && x.Type.TypeParams != nil && len(x.Type.TypeParams.List) > 0 {
				genericFuncs[x.Name.Name] = true
			}
		case *ast.GenDecl:
			for _, s := range x.Specs {
				if ts, ok := s.(*ast.TypeSpec); ok && ts.Name != nil {
					localTypes[ts.Name.Name] = true
				}
			}
		}
	}
	imports := map[string]bool{}
	for _, is := range file.Imports {
		if is == nil || is.Path == nil {
			continue
		}
		if is.Name != nil {
			if is.Name.Name != "_" && is.Name.Name != "." {
				imports[is.Name.Name] = true
			}
			continue
		}
		if p, err := strconv.Unquote(is.Path.Value); err == nil {
			imports[p[strings.LastIndex(p, "/")+1:]] = true
		}
	}

	callable := func(e ast.Expr) (ident *ast.Ident, qualified bool, ok bool) {
		switch x := e.(type) {
		case *ast.Ident:
			return x, false, x.Name != "" && !localTypes[x.Name]
		case *ast.SelectorExpr:
			if id, isIdent := x.X.(*ast.Ident); isIdent && x.Sel != nil && x.Sel.Name != "" {
				return id, true, true
			}
		}
		return nil, false, false
	}
	var typeLike func(e ast.Expr) bool
	typeLike = func(e ast.Expr) bool {
		switch x := e.(type) {
		case *ast.Ident:
			return goPredeclaredTypes[x.Name] || localTypes[x.Name]
		case *ast.ArrayType, *ast.MapType, *ast.ChanType, *ast.FuncType, *ast.StructType, *ast.InterfaceType:
			return true
		case *ast.StarExpr:
			return typeLike(x.X)
		case *ast.ParenExpr:
			return typeLike(x.X)
		}
		return false
	}
	nameLike := func(e ast.Expr) bool {
		switch x := e.(type) {
		case *ast.Ident:
			return x.Name != ""
		case *ast.SelectorExpr:
			_, isIdent := x.X.(*ast.Ident)
			return isIdent
		}
		return false
	}

	ast.Inspect(file, func(n ast.Node) bool {
		call, isCall := n.(*ast.CallExpr)
		if !isCall {
			return true
		}
		switch fn := call.Fun.(type) {
		case *ast.IndexListExpr:
			if _, _, ok := callable(fn.X); ok {
				call.Fun = fn.X
			}
		case *ast.IndexExpr:
			id, qualified, ok := callable(fn.X)
			if !ok {
				break
			}
			switch {
			case typeLike(fn.Index),
				!qualified && genericFuncs[id.Name],
				qualified && imports[id.Name] && nameLike(fn.Index):
				call.Fun = fn.X
			}
		}
		return true
	})
}

var goPredeclaredTypes = map[string]bool{
	"any": true, "bool": true, "byte": true, "comparable": true, "complex64": true, "complex128": true,
	"error": true, "float32": true, "float64": true, "int": true, "int8": true, "int16": true, "int32": true,
	"int64": true, "rune": true, "string": true, "uint": true, "uint8": true, "uint16": true, "uint32": true,
	"uint64": true, "uintptr": true,
}
