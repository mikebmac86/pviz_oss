// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/pkgindex.go: part of package main (see main.go).
package main

import (
	"fmt"
	"go/ast"
	"go/build"
	"go/parser"
	"go/token"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
)

// PkgIndexReq names one package directory to index. Key is an opaque
// caller-chosen identifier (the Python provider uses "<source>:<import path>");
// Dir is an absolute directory the trusted Python side located in the
// installed GOROOT, the repository vendor tree or the local module cache.
// The helper never derives a directory itself and never runs the go command:
// no network, no module download, no toolchain switch.
type PkgIndexReq struct {
	Key string `json:"key"`
	Dir string `json:"dir"`
}

// HelperEnv is the helper's own runtime environment (ReportEnv): the GOROOT
// its toolchain was built for, and the GOOS/GOARCH used for build-constraint
// evaluation by indexPackageDir.
type HelperEnv struct {
	Goroot string `json:"goroot"`
	Goos   string `json:"goos"`
	Goarch string `json:"goarch"`
}

// PkgTypeRef is a type expression `T`, `*T`, `q.T` or `*q.T` with q
// resolved to the import path of the declaring file's import (ImportPath
// empty for a same-package reference). Ok=false for any other shape.
type PkgTypeRef struct {
	Qualifier  string `json:"qualifier,omitempty"`
	ImportPath string `json:"import_path,omitempty"`
	Name       string `json:"name,omitempty"`
	IsPointer  bool   `json:"is_pointer,omitempty"`
	Ok         bool   `json:"ok"`
}

// PkgTypeIndex is one top-level type declaration of an indexed package.
type PkgTypeIndex struct {
	Kind         string       `json:"kind"` // struct|interface|alias|other
	Generic      bool         `json:"generic,omitempty"`
	FieldNames   []string     `json:"field_names,omitempty"`
	Embeds       []PkgTypeRef `json:"embeds,omitempty"`
	IfaceMethods []string     `json:"iface_methods,omitempty"`
	IfaceEmbeds  []PkgTypeRef `json:"iface_embeds,omitempty"`
	AliasOf      *PkgTypeRef  `json:"alias_of,omitempty"`
	// PVIZ-217 (PASS-81): field types / underlying type / interface method
	// results rendered with import paths (`{=path.T}`; `{T}` = this package).
	Fields          []FieldTypeRef        `json:"fields,omitempty"`
	Underlying      string                `json:"underlying,omitempty"`
	IfaceMethodSigs []PkgIfaceMethodIndex `json:"iface_method_sigs,omitempty"`
	// Decls > 1 means the name is declared in several files that all pass
	// the build constraints (should not compile; treated as unknown).
	Decls int `json:"decls"`
}

// PkgMethodIndex is one method declaration (exported or not) with its
// exact receiver form.
type PkgMethodIndex struct {
	Recv        string `json:"recv"`
	RecvPtr     bool   `json:"recv_ptr,omitempty"`
	RecvGeneric bool   `json:"recv_generic,omitempty"`
	Name        string `json:"name"`
	// Results (PVIZ-217): declared result types, rendered with import paths.
	Results []string `json:"results,omitempty"`
}

// PkgIfaceMethodIndex is one explicitly listed interface method with its
// rendered declared results (PVIZ-217).
type PkgIfaceMethodIndex struct {
	Name    string   `json:"name"`
	Results []string `json:"results,omitempty"`
}

// PkgFuncIndex is one exported package-level function. Result is set only
// when the function is non-generic and returns exactly one value whose type
// is a (pointer to a) named type.
type PkgFuncIndex struct {
	Result *PkgTypeRef `json:"result,omitempty"`
	// Results (PVIZ-200, PASS-72): every declared result value in order
	// (one entry per value) of a non-generic function; entries are Ok only
	// for (pointers to) named types. Absent for generic functions.
	Results []PkgTypeRef `json:"results,omitempty"`
	// ResultTypes (PVIZ-217): every result rendered with import paths.
	ResultTypes []string `json:"result_types,omitempty"`
}

// PkgVarIndex is one exported package-level variable (PVIZ-200): its
// explicit declared type, else its composite-literal initializer type;
// Type.Ok=false otherwise. Decls > 1: declared in several files.
type PkgVarIndex struct {
	Type  PkgTypeRef `json:"type"`
	Decls int        `json:"decls"`
	// PVIZ-217: rendered non-named declared type, or the symbolic static
	// type of the initializer (`var Stdout = NewFile(...)`).
	TypeText string    `json:"type_text,omitempty"`
	Chain    *ChainRef `json:"chain,omitempty"`
}

// PkgIndex is the declaration index of one package directory, restricted to
// the files that satisfy build constraints for the helper's GOOS/GOARCH with
// cgo disabled (deterministic, environment-independent) and excluding
// _test.go files.
type PkgIndex struct {
	Status  string                   `json:"status"` // ok|no_go_files|error
	Error   string                   `json:"error,omitempty"`
	Name    string                   `json:"name,omitempty"`
	Files   []string                 `json:"files,omitempty"`
	Types   map[string]*PkgTypeIndex `json:"types,omitempty"`
	Methods []PkgMethodIndex         `json:"methods,omitempty"`
	Funcs   map[string]*PkgFuncIndex `json:"funcs,omitempty"`
	Vars    map[string]*PkgVarIndex  `json:"vars,omitempty"`
}

// defaultImportName is the package name an unaliased import of path is
// conventionally bound to: the last path element, skipping a trailing
// major-version element ("math/rand/v2" -> "rand"). Returns "" when the
// element is not an identifier (e.g. "gopkg.in/yaml.v3"): such a qualifier
// is left unresolved rather than guessed.
func defaultImportName(path string) string {
	parts := strings.Split(path, "/")
	last := parts[len(parts)-1]
	if len(parts) > 1 && len(last) > 1 && last[0] == 'v' {
		if _, err := strconv.Atoi(last[1:]); err == nil {
			last = parts[len(parts)-2]
		}
	}
	if !token.IsIdentifier(last) {
		return ""
	}
	return last
}

func pkgTypeRefOf(expr ast.Expr, imports map[string]string) PkgTypeRef {
	e := expr
	isPtr := false
	if star, isStar := e.(*ast.StarExpr); isStar {
		e = star.X
		isPtr = true
	}
	switch t := e.(type) {
	case *ast.Ident:
		if t.Name != "" {
			return PkgTypeRef{Name: t.Name, IsPointer: isPtr, Ok: true}
		}
	case *ast.SelectorExpr:
		if id, isIdent := t.X.(*ast.Ident); isIdent && id.Name != "" && t.Sel != nil && t.Sel.Name != "" {
			path, known := imports[id.Name]
			return PkgTypeRef{Qualifier: id.Name, ImportPath: path, Name: t.Sel.Name, IsPointer: isPtr, Ok: known}
		}
	}
	return PkgTypeRef{IsPointer: isPtr, Ok: false}
}

func indexPackageDir(dir string) *PkgIndex {
	out := &PkgIndex{Status: "ok"}
	if dir == "" || !filepath.IsAbs(dir) {
		out.Status, out.Error = "error", "dir_not_absolute"
		return out
	}
	ctxt := build.Default
	ctxt.GOOS = runtime.GOOS
	ctxt.GOARCH = runtime.GOARCH
	ctxt.CgoEnabled = false
	ctxt.GOPATH = ""
	ctxt.BuildTags = nil
	bpkg, err := ctxt.ImportDir(dir, build.IgnoreVendor)
	if err != nil {
		if _, noGo := err.(*build.NoGoError); noGo {
			out.Status = "no_go_files"
			return out
		}
		out.Status, out.Error = "error", snip(err.Error())
		return out
	}
	out.Name = bpkg.Name
	names := append([]string{}, bpkg.GoFiles...)
	sort.Strings(names)
	out.Files = names
	out.Types = map[string]*PkgTypeIndex{}
	out.Funcs = map[string]*PkgFuncIndex{}
	out.Vars = map[string]*PkgVarIndex{}
	// `var DefaultServeMux = &defaultServeMux` (net/http): an exported var initialised with the address of a
	// package var whose type is declared. The declared types of every package var (exported or not, any file) and
	// the exported vars waiting for one are collected here and joined after the last file.
	declTypes := map[string]PkgTypeRef{}
	declCount := map[string]int{}
	addrOf := map[string]string{}
	for _, nm := range names {
		fset := token.NewFileSet()
		file, perr := parser.ParseFile(fset, filepath.Join(dir, nm), nil, parser.SkipObjectResolution)
		if perr != nil || file == nil {
			out.Status, out.Error = "error", snip(fmt.Sprintf("%s: %v", nm, perr))
			return out
		}
		normalizeGenericCalls(file)
		imports := map[string]string{}
		for _, is := range file.Imports {
			path, uerr := strconv.Unquote(is.Path.Value)
			if uerr != nil || path == "" {
				continue
			}
			q := defaultImportName(path)
			if is.Name != nil {
				q = is.Name.Name
			}
			if q == "" || q == "_" || q == "." {
				continue
			}
			imports[q] = path
		}
		// PVIZ-217: package-level chains (`var Stdout = NewFile(...)`).
		importNames := map[string]bool{}
		for q := range imports {
			importNames[q] = true
		}
		pctx := &goWalkCtx{locals: map[string]bool{}, importNames: importNames, pkgNames: fileNonVarNames(file)}
		for _, decl := range file.Decls {
			switch d := decl.(type) {
			case *ast.FuncDecl:
				if d.Name == nil || d.Name.Name == "" {
					continue
				}
				if d.Recv != nil && len(d.Recv.List) > 0 {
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
					out.Methods = append(out.Methods, PkgMethodIndex{
						Recv: rt, RecvPtr: ptr, RecvGeneric: isIdx || isIdxList, Name: d.Name.Name,
						Results: resultTextsOf(d.Type.Results, imports),
					})
					continue
				}
				if !ast.IsExported(d.Name.Name) {
					continue
				}
				fi := &PkgFuncIndex{}
				ft := d.Type
				if ft != nil && ft.TypeParams == nil && ft.Results != nil && len(ft.Results.List) == 1 && len(ft.Results.List[0].Names) <= 1 {
					if r := pkgTypeRefOf(ft.Results.List[0].Type, imports); r.Ok {
						fi.Result = &r
					}
				}
				if ft != nil && ft.TypeParams == nil && ft.Results != nil {
					fi.ResultTypes = resultTextsOf(ft.Results, imports)
					for _, f := range ft.Results.List {
						n := len(f.Names)
						if n == 0 {
							n = 1
						}
						r := pkgTypeRefOf(f.Type, imports)
						for i := 0; i < n; i++ {
							fi.Results = append(fi.Results, r)
						}
					}
				}
				out.Funcs[d.Name.Name] = fi
			case *ast.GenDecl:
				if d.Tok == token.VAR {
					for _, spec := range d.Specs {
						vs, ok := spec.(*ast.ValueSpec)
						if !ok {
							continue
						}
						for i, nm := range vs.Names {
							if nm != nil && nm.Name != "_" {
								declCount[nm.Name]++
								if vs.Type != nil {
									declTypes[nm.Name] = pkgTypeRefOf(vs.Type, imports)
								}
							}
							if nm == nil || !ast.IsExported(nm.Name) {
								continue
							}
							if vi := out.Vars[nm.Name]; vi != nil {
								vi.Decls++
								continue
							}
							vi := &PkgVarIndex{Decls: 1}
							if vs.Type != nil {
								vi.Type = pkgTypeRefOf(vs.Type, imports)
								if !vi.Type.Ok {
									vi.TypeText, _ = renderTypeWith(vs.Type, imports)
								}
							} else if len(vs.Values) == len(vs.Names) {
								if q, tn, isPtr, ok := compositeLitType(vs.Values[i]); ok {
									path, known := "", true
									if q != "" {
										path, known = imports[q]
									}
									vi.Type = PkgTypeRef{Qualifier: q, ImportPath: path, Name: tn, IsPointer: isPtr, Ok: known}
								} else if u, isU := vs.Values[i].(*ast.UnaryExpr); isU && u.Op == token.AND {
									if id, isID := u.X.(*ast.Ident); isID && id.Name != "" {
										addrOf[nm.Name] = id.Name
									}
								} else {
									vi.TypeText, vi.Chain, _ = varInitStatic(vs.Values[i], 0, 0, pctx, imports)
								}
							} else if len(vs.Values) == 1 {
								vi.TypeText, vi.Chain, _ = varInitStatic(vs.Values[0], i, len(vs.Names), pctx, imports)
							}
							if vi.Chain != nil && vi.Chain.Qualifier != "" {
								if vi.Chain.QualifierPath = imports[vi.Chain.Qualifier]; vi.Chain.QualifierPath == "" {
									vi.Chain = nil
								}
							}
							out.Vars[nm.Name] = vi
						}
					}
					continue
				}
				if d.Tok != token.TYPE {
					continue
				}
				for _, spec := range d.Specs {
					ts, ok := spec.(*ast.TypeSpec)
					if !ok || ts.Name == nil || ts.Name.Name == "" {
						continue
					}
					ti := out.Types[ts.Name.Name]
					if ti != nil {
						ti.Decls++
						continue
					}
					ti = &PkgTypeIndex{
						Kind: typeKindFromSpec(ts), Decls: 1,
						Generic: ts.TypeParams != nil && len(ts.TypeParams.List) > 0,
					}
					out.Types[ts.Name.Name] = ti
					if ts.Assign.IsValid() {
						ti.Kind = "alias"
						r := pkgTypeRefOf(ts.Type, imports)
						ti.AliasOf = &r
						continue
					}
					switch t := ts.Type.(type) {
					case *ast.StructType:
						if t.Fields == nil {
							continue
						}
						for _, f := range t.Fields.List {
							text, _ := renderTypeWith(f.Type, imports)
							if len(f.Names) == 0 {
								r := pkgTypeRefOf(f.Type, imports)
								if !r.Ok && r.Name == "" {
									// generic instantiation etc.: keep the
									// embed (unknown) so promotion is never
									// claimed through it
									if sel, isSel := stripStar(f.Type).(*ast.SelectorExpr); isSel && sel.Sel != nil {
										r.Name = sel.Sel.Name
									} else if id, isId := stripStar(f.Type).(*ast.Ident); isId {
										r.Name = id.Name
									}
								}
								ti.Embeds = append(ti.Embeds, r)
								if r.Name != "" {
									ti.FieldNames = append(ti.FieldNames, r.Name)
									ti.Fields = append(ti.Fields, FieldTypeRef{Name: r.Name, Type: text, Embedded: true})
								}
								continue
							}
							for _, fn := range f.Names {
								if fn != nil && fn.Name != "" {
									ti.FieldNames = append(ti.FieldNames, fn.Name)
									ti.Fields = append(ti.Fields, FieldTypeRef{Name: fn.Name, Type: text})
								}
							}
						}
						sort.Strings(ti.FieldNames)
						sort.SliceStable(ti.Fields, func(i, j int) bool { return ti.Fields[i].Name < ti.Fields[j].Name })
					case *ast.InterfaceType:
						if t.Methods == nil {
							continue
						}
						for _, m := range t.Methods.List {
							if len(m.Names) == 0 {
								ti.IfaceEmbeds = append(ti.IfaceEmbeds, pkgTypeRefOf(m.Type, imports))
								continue
							}
							for _, mn := range m.Names {
								if mn != nil && mn.Name != "" {
									ti.IfaceMethods = append(ti.IfaceMethods, mn.Name)
									if ft, isFunc := m.Type.(*ast.FuncType); isFunc {
										ti.IfaceMethodSigs = append(ti.IfaceMethodSigs, PkgIfaceMethodIndex{
											Name: mn.Name, Results: resultTextsOf(ft.Results, imports),
										})
									}
								}
							}
						}
						sort.Strings(ti.IfaceMethods)
						sort.SliceStable(ti.IfaceMethodSigs, func(i, j int) bool { return ti.IfaceMethodSigs[i].Name < ti.IfaceMethodSigs[j].Name })
					default:
						if ti.Kind == "other" {
							ti.Underlying, _ = renderTypeWith(ts.Type, imports)
						}
					}
				}
			}
		}
	}
	sort.Slice(out.Methods, func(i, j int) bool {
		a, b := out.Methods[i], out.Methods[j]
		if a.Recv != b.Recv {
			return a.Recv < b.Recv
		}
		if a.Name != b.Name {
			return a.Name < b.Name
		}
		return !a.RecvPtr && b.RecvPtr
	})
	for name, target := range addrOf {
		ref, known := declTypes[target]
		if vi := out.Vars[name]; vi != nil && known && declCount[target] == 1 && ref.Ok && !ref.IsPointer {
			ref.IsPointer = true
			vi.Type = ref
		}
	}
	return out
}

func stripStar(e ast.Expr) ast.Expr {
	if star, isStar := e.(*ast.StarExpr); isStar {
		return star.X
	}
	return e
}
