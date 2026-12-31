// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/ifaces.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"sort"
	"strings"
)

// FuncSigRef is one method signature: parameter and result types in
// declaration order (parameter/result NAMES are irrelevant to Go type
// identity and are dropped). SigOk is false when any type expression uses a
// shape renderGoType does not render exactly (non-empty inline struct or
// interface literal, non-literal array length, ...): such a signature is
// UNKNOWN, never approximated.
type FuncSigRef struct {
	Params   []string `json:"params,omitempty"`
	Results  []string `json:"results,omitempty"`
	Variadic bool     `json:"variadic,omitempty"`
	SigOk    bool     `json:"sig_ok"`
}

// MethodSigRef is one concrete method declaration with its signature.
// RecvGeneric marks a receiver of a generic type (`func (s *Stack[T]) ...`),
// whose method set depends on instantiation and is out of scope.
type MethodSigRef struct {
	Recv        string     `json:"recv"`
	RecvPtr     bool       `json:"recv_ptr,omitempty"`
	RecvGeneric bool       `json:"recv_generic,omitempty"`
	Name        string     `json:"name"`
	Sig         FuncSigRef `json:"sig"`
	Line        int        `json:"line,omitempty"`
	// RecvTypeParams (PVIZ-234, PASS-91): the type parameter names of a
	// generic receiver (`Stack[T]` -> ["T"]); a declared result naming one
	// of them is never typed.
	RecvTypeParams []string `json:"recv_type_params,omitempty"`
}

// FieldTypeRef is one struct field and its rendered type (PVIZ-217).
type FieldTypeRef struct {
	Name     string `json:"name"`
	Type     string `json:"type"`
	Embedded bool   `json:"embedded,omitempty"`
}

// TypeEmbedRef is one anonymous struct field (Ok=false for shapes that are
// not a bare / pointer-to / package-qualified named type, e.g. a generic
// instantiation `Base[int]`) or one embedded element of an interface.
type TypeEmbedRef struct {
	Qualifier string `json:"qualifier,omitempty"`
	Name      string `json:"name,omitempty"`
	IsPointer bool   `json:"is_pointer,omitempty"`
	Ok        bool   `json:"ok"`
	// Local (PVIZ-234): the embedded name is a function-local type (only in
	// LocalTypeRef.Embeds); its members are not modeled.
	Local bool `json:"local,omitempty"`
}

// IfaceMethodSigRef is one method directly declared in an interface.
type IfaceMethodSigRef struct {
	Name string     `json:"name"`
	Sig  FuncSigRef `json:"sig"`
	Line int        `json:"line,omitempty"`
}

// TypeDeclRef is one top-level type declaration.
//
//   - struct: FieldNames lists every field name at depth 0, including the
//     implicit name of each embedded field; Embeds lists each embedded field.
//   - interface: IfaceMethods lists directly declared methods; IfaceEmbeds
//     lists embedded named elements (`Reader`, `io.Writer`, `comparable`);
//     IfaceTypeTerms is true when the interface contains a union (`A | B`),
//     an approximation element (`~int`), or any other non-named type term --
//     i.e. it is a constraint interface whose type set is not described by
//     its method set alone.
//   - Generic is true when the declaration has type parameters.
type TypeDeclRef struct {
	Name           string              `json:"name"`
	Kind           string              `json:"kind"` // struct|interface|alias|other
	Generic        bool                `json:"generic,omitempty"`
	FieldNames     []string            `json:"field_names,omitempty"`
	Embeds         []TypeEmbedRef      `json:"embeds,omitempty"`
	IfaceMethods   []IfaceMethodSigRef `json:"iface_methods,omitempty"`
	IfaceEmbeds    []TypeEmbedRef      `json:"iface_embeds,omitempty"`
	IfaceTypeTerms bool                `json:"iface_type_terms,omitempty"`
	Line           int                 `json:"line,omitempty"`
	// PVIZ-217 (PASS-81): every struct field (embedded ones under their
	// type name) with its renderGoType text ("" = not renderable), and for
	// a defined non-struct, non-interface type its underlying type text.
	Fields     []FieldTypeRef `json:"fields,omitempty"`
	Underlying string         `json:"underlying,omitempty"`
	// TypeParams (PVIZ-234, PASS-91): a generic type's type parameter names;
	// a field or underlying text naming one of them is never typed.
	TypeParams []string `json:"type_params,omitempty"`
}

// IfaceAssertionRef is one package-level compile-time satisfaction
// assertion `var _ I = (*T)(nil)` / `var _ I = &T{}` / `var _ I = T{}` /
// `var _ I = new(T)`. If the package compiles, the Go compiler itself has
// proven that the asserted form of T satisfies I.
type IfaceAssertionRef struct {
	IfaceQualifier string `json:"iface_qualifier,omitempty"`
	Iface          string `json:"iface"`
	TypeQualifier  string `json:"type_qualifier,omitempty"`
	TypeName       string `json:"type_name"`
	IsPointer      bool   `json:"is_pointer,omitempty"`
	Line           int    `json:"line,omitempty"`
}

// renderGoType renders a type expression as canonical text. Every named
// type becomes a `{Name}` or `{qualifier.Name}` token (resolved later in
// Python); everything else is rendered structurally. ok=false for any shape
// that cannot be rendered with exact Go type identity.
func renderGoType(expr ast.Expr) (string, bool) { return renderTypeWith(expr, nil) }

// renderTypeWith is renderGoType; with imports (qualifier -> import path)
// a qualified named type renders as `{=path.Name}` (PVIZ-217's external
// index), an unknown qualifier failing.
func renderTypeWith(expr ast.Expr, imports map[string]string) (string, bool) {
	return renderTypeEnv(expr, imports, nil)
}

// renderTypeEnv is renderTypeWith inside a function scope (PVIZ-234,
// PASS-91): a name env binds as a local type renders as that type's
// `{<local#N:Name>}` token (an alias of a named type as its target), and a
// type parameter, a value name or a shadowed qualifier is not renderable.
func renderTypeEnv(expr ast.Expr, imports map[string]string, env map[string]goBinding) (string, bool) {
	switch t := expr.(type) {
	case *ast.Ident:
		if t.Name == "" {
			return "", false
		}
		if b, bound := env[t.Name]; bound {
			if b.kind != "localtype" {
				return "", false
			}
			if b.localID != "" {
				return "{" + b.localID + "}", true
			}
			if b.declQualifier != "" {
				return "{" + b.declQualifier + "." + b.declTypeSimple + "}", true
			}
			return "{" + b.declTypeSimple + "}", true
		}
		return "{" + t.Name + "}", true
	case *ast.SelectorExpr:
		id, isIdent := t.X.(*ast.Ident)
		if !isIdent || id.Name == "" || t.Sel == nil || t.Sel.Name == "" {
			return "", false
		}
		if _, shadowed := env[id.Name]; shadowed {
			return "", false
		}
		if imports != nil {
			path, known := imports[id.Name]
			if !known || path == "" {
				return "", false
			}
			return "{=" + path + "." + t.Sel.Name + "}", true
		}
		return "{" + id.Name + "." + t.Sel.Name + "}", true
	case *ast.ParenExpr:
		return renderTypeEnv(t.X, imports, env)
	case *ast.StarExpr:
		inner, ok := renderTypeEnv(t.X, imports, env)
		return "*" + inner, ok
	case *ast.ArrayType:
		elt, ok := renderTypeEnv(t.Elt, imports, env)
		if !ok {
			return "", false
		}
		if t.Len == nil {
			return "[]" + elt, true
		}
		if lit, isLit := t.Len.(*ast.BasicLit); isLit && lit.Kind == token.INT {
			return "[" + lit.Value + "]" + elt, true
		}
		return "", false // constant-expression / `[...]` length: identity not decidable syntactically
	case *ast.MapType:
		k, okK := renderTypeEnv(t.Key, imports, env)
		v, okV := renderTypeEnv(t.Value, imports, env)
		return "map[" + k + "]" + v, okK && okV
	case *ast.ChanType:
		v, ok := renderTypeEnv(t.Value, imports, env)
		switch t.Dir {
		case ast.SEND:
			return "chan<- " + v, ok
		case ast.RECV:
			return "<-chan " + v, ok
		default:
			return "chan " + v, ok
		}
	case *ast.FuncType:
		sig := funcSigEnv(t, imports, env)
		if !sig.SigOk {
			return "", false
		}
		return renderSigText(sig), true
	case *ast.InterfaceType:
		if t.Methods == nil || len(t.Methods.List) == 0 {
			return "interface{}", true
		}
		return "", false
	case *ast.StructType:
		if t.Fields == nil || len(t.Fields.List) == 0 {
			return "struct{}", true
		}
		return "", false
	case *ast.IndexExpr:
		base, ok := renderTypeEnv(t.X, imports, env)
		arg, okA := renderTypeEnv(t.Index, imports, env)
		return base + "[" + arg + "]", ok && okA
	case *ast.IndexListExpr:
		base, ok := renderTypeEnv(t.X, imports, env)
		parts := make([]string, 0, len(t.Indices))
		for _, ix := range t.Indices {
			s, okI := renderTypeEnv(ix, imports, env)
			ok = ok && okI
			parts = append(parts, s)
		}
		return base + "[" + strings.Join(parts, ",") + "]", ok
	}
	return "", false
}

func renderSigText(sig FuncSigRef) string {
	params := append([]string(nil), sig.Params...)
	if sig.Variadic && len(params) > 0 {
		params[len(params)-1] = "..." + params[len(params)-1]
	}
	return "func(" + strings.Join(params, ",") + ")(" + strings.Join(sig.Results, ",") + ")"
}

func expandFieldTypes(fl *ast.FieldList) (out []string, variadic bool, ok bool) {
	return expandFieldTypesEnv(fl, nil, nil)
}

func expandFieldTypesEnv(fl *ast.FieldList, imports map[string]string, env map[string]goBinding) (out []string, variadic bool, ok bool) {
	ok = true
	if fl == nil {
		return nil, false, true
	}
	for i, f := range fl.List {
		te := f.Type
		if el, isEll := te.(*ast.Ellipsis); isEll {
			if i != len(fl.List)-1 {
				ok = false
			}
			variadic = true
			te = el.Elt
		}
		s, okT := renderTypeEnv(te, imports, env)
		if !okT {
			ok = false
		}
		n := len(f.Names)
		if n == 0 {
			n = 1
		}
		for k := 0; k < n; k++ {
			out = append(out, s)
		}
	}
	return out, variadic, ok
}

func funcSigOf(ft *ast.FuncType) FuncSigRef { return funcSigEnv(ft, nil, nil) }

// funcSigEnv is funcSigOf rendered with renderTypeEnv (PVIZ-234).
func funcSigEnv(ft *ast.FuncType, imports map[string]string, env map[string]goBinding) FuncSigRef {
	if ft == nil {
		return FuncSigRef{}
	}
	params, variadic, okP := expandFieldTypesEnv(ft.Params, imports, env)
	results, resVariadic, okR := expandFieldTypesEnv(ft.Results, imports, env)
	return FuncSigRef{
		Params: params, Results: results, Variadic: variadic,
		SigOk: okP && okR && !resVariadic && ft.TypeParams == nil,
	}
}

func embedRefOf(expr ast.Expr) TypeEmbedRef {
	e := expr
	isPtr := false
	if star, isStar := e.(*ast.StarExpr); isStar {
		e = star.X
		isPtr = true
	}
	switch t := e.(type) {
	case *ast.Ident:
		if t.Name != "" {
			return TypeEmbedRef{Name: t.Name, IsPointer: isPtr, Ok: true}
		}
	case *ast.SelectorExpr:
		if id, isIdent := t.X.(*ast.Ident); isIdent && id.Name != "" && t.Sel != nil && t.Sel.Name != "" {
			return TypeEmbedRef{Qualifier: id.Name, Name: t.Sel.Name, IsPointer: isPtr, Ok: true}
		}
	}
	return TypeEmbedRef{IsPointer: isPtr, Ok: false}
}

// extractInterfaceSatisfactionEvidence is PVIZ-077's single entry point;
// see the record types above for the exact (syntactic, non-resolving)
// contract.
func extractInterfaceSatisfactionEvidence(fset *token.FileSet, file *ast.File) (sigs []MethodSigRef, decls []TypeDeclRef, asserts []IfaceAssertionRef) {
	if file == nil {
		return nil, nil, nil
	}
	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			if d.Name == nil || d.Recv == nil || len(d.Recv.List) == 0 {
				continue
			}
			rt, ptr := receiverTypeName(d.Recv.List[0].Type)
			if rt == "" {
				continue
			}
			recvExpr := d.Recv.List[0].Type
			if star, isStar := recvExpr.(*ast.StarExpr); isStar {
				recvExpr = star.X
			}
			_, isIdx := recvExpr.(*ast.IndexExpr)
			_, isIdxList := recvExpr.(*ast.IndexListExpr)
			ln, _ := posLineCol(fset, d.Pos())
			sigs = append(sigs, MethodSigRef{
				Recv: rt, RecvPtr: ptr, RecvGeneric: isIdx || isIdxList,
				Name: d.Name.Name, Sig: funcSigOf(d.Type), Line: ln,
				RecvTypeParams: recvTypeParamNames(d.Recv),
			})

		case *ast.GenDecl:
			switch d.Tok {
			case token.TYPE:
				for _, spec := range d.Specs {
					ts, ok := spec.(*ast.TypeSpec)
					if !ok || ts.Name == nil || ts.Name.Name == "" {
						continue
					}
					ln, _ := posLineCol(fset, ts.Pos())
					td := TypeDeclRef{
						Name: ts.Name.Name, Kind: typeKindFromSpec(ts),
						Generic: ts.TypeParams != nil && len(ts.TypeParams.List) > 0, Line: ln,
						TypeParams: typeParamNames(ts.TypeParams),
					}
					switch t := ts.Type.(type) {
					case *ast.StructType:
						if t.Fields != nil {
							for _, f := range t.Fields.List {
								text, _ := renderGoType(f.Type)
								if len(f.Names) == 0 {
									er := embedRefOf(f.Type)
									td.Embeds = append(td.Embeds, er)
									if er.Ok {
										td.FieldNames = append(td.FieldNames, er.Name)
										td.Fields = append(td.Fields, FieldTypeRef{Name: er.Name, Type: text, Embedded: true})
									}
									continue
								}
								for _, nm := range f.Names {
									if nm != nil && nm.Name != "" {
										td.FieldNames = append(td.FieldNames, nm.Name)
										td.Fields = append(td.Fields, FieldTypeRef{Name: nm.Name, Type: text})
									}
								}
							}
						}
					case *ast.InterfaceType:
						if t.Methods != nil {
							for _, m := range t.Methods.List {
								if len(m.Names) == 0 {
									switch m.Type.(type) {
									case *ast.Ident, *ast.SelectorExpr:
										td.IfaceEmbeds = append(td.IfaceEmbeds, embedRefOf(m.Type))
									default:
										// union, ~approximation, generic instantiation, inline literal ...
										td.IfaceTypeTerms = true
									}
									continue
								}
								ft, isFunc := m.Type.(*ast.FuncType)
								if !isFunc {
									continue
								}
								for _, nm := range m.Names {
									if nm == nil || nm.Name == "" {
										continue
									}
									mln, _ := posLineCol(fset, nm.Pos())
									td.IfaceMethods = append(td.IfaceMethods, IfaceMethodSigRef{
										Name: nm.Name, Sig: funcSigOf(ft), Line: mln,
									})
								}
							}
						}
					default:
						if td.Kind == "other" {
							td.Underlying, _ = renderGoType(ts.Type)
						}
					}
					decls = append(decls, td)
				}

			case token.VAR:
				for _, spec := range d.Specs {
					vs, ok := spec.(*ast.ValueSpec)
					if !ok || vs.Type == nil || len(vs.Names) != 1 || len(vs.Values) != 1 {
						continue
					}
					if vs.Names[0] == nil || vs.Names[0].Name != "_" {
						continue
					}
					if _, isStar := vs.Type.(*ast.StarExpr); isStar {
						continue
					}
					iq, iname, okI := declaredTypeOf(vs.Type)
					if !okI {
						continue
					}
					tq, tname, isPtr, okT := assertedConcreteOf(vs.Values[0])
					if !okT {
						continue
					}
					ln, _ := posLineCol(fset, vs.Pos())
					asserts = append(asserts, IfaceAssertionRef{
						IfaceQualifier: iq, Iface: iname, TypeQualifier: tq, TypeName: tname,
						IsPointer: isPtr, Line: ln,
					})
				}
			}
		}
	}
	sort.SliceStable(sigs, func(i, j int) bool {
		if sigs[i].Recv != sigs[j].Recv {
			return sigs[i].Recv < sigs[j].Recv
		}
		if sigs[i].Name != sigs[j].Name {
			return sigs[i].Name < sigs[j].Name
		}
		return sigs[i].Line < sigs[j].Line
	})
	sort.SliceStable(decls, func(i, j int) bool {
		if decls[i].Name != decls[j].Name {
			return decls[i].Name < decls[j].Name
		}
		return decls[i].Line < decls[j].Line
	})
	sort.SliceStable(asserts, func(i, j int) bool { return asserts[i].Line < asserts[j].Line })
	return sigs, decls, asserts
}

// assertedConcreteOf recognizes the concrete operand of a compile-time
// assertion: `(*T)(nil)`, `&T{...}`, `T{...}`, `new(T)` (and the
// package-qualified variants). Anything else returns ok=false.
func assertedConcreteOf(expr ast.Expr) (qualifier string, typeName string, isPointer bool, ok bool) {
	if q, t, ptr, okLit := compositeLitType(expr); okLit {
		return q, t, ptr, true
	}
	call, isCall := expr.(*ast.CallExpr)
	if !isCall || len(call.Args) != 1 {
		return "", "", false, false
	}
	if fn, isIdent := call.Fun.(*ast.Ident); isIdent && fn.Name == "new" {
		q, t, okT := declaredTypeOf(call.Args[0])
		if _, isStar := call.Args[0].(*ast.StarExpr); isStar || !okT {
			return "", "", false, false
		}
		return q, t, true, true
	}
	paren, isParen := call.Fun.(*ast.ParenExpr)
	if !isParen {
		return "", "", false, false
	}
	star, isStar := paren.X.(*ast.StarExpr)
	if !isStar {
		return "", "", false, false
	}
	if arg, isIdent := call.Args[0].(*ast.Ident); !isIdent || arg.Name != "nil" {
		return "", "", false, false
	}
	q, t, okT := declaredTypeOf(star.X)
	if _, nested := star.X.(*ast.StarExpr); nested || !okT {
		return "", "", false, false
	}
	return q, t, true, true
}
