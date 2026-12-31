// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/bindings.go: part of package main (see main.go).
package main

import (
	"go/ast"
	"go/token"
	"go/types"
	"strconv"
	"strings"
	"unicode/utf8"
)

type goBinding struct {
	// kind is "producer" (qualifier/funcName populated) or "typed"
	// (declQualifier/declTypeSimple populated) -- see ReceiverBindRef.BindKind.
	kind           string
	qualifier      string
	funcName       string
	declQualifier  string
	declTypeSimple string
	// PVIZ-103 (PASS-44): the variable's own STATIC type, when it was written
	// explicitly (`var x T`, `var x T = ...`, a parameter) or is implied by a
	// `x := T{...}` / `x := &T{...}` declaration. Go never changes a
	// variable's static type, so this survives reassignment and is the
	// fallback evidence when the dynamic binding above is unproven or lost.
	hasStatic        bool
	staticQualifier  string
	staticTypeSimple string
	// PVIZ-200 (PASS-72): "producer" from a multi-value assignment: result
	// resultIndex of resultCount (>= 2).
	resultIndex int
	resultCount int
	// kind "pkgvar": the package-level variable varQualifier.varName.
	varQualifier string
	varName      string
	// varIsStatic: the variable's own static type IS that package-level
	// variable's static type (the variable itself, or a `:=` copy), so the
	// binding survives rebinding/escape like a static type.
	varIsStatic bool
	// kind "container": the variable's static type is an unnamed
	// slice/array/map/chan (container) whose key/element is the named type
	// keyQ.keyT / elemQ.elemT ("" = not a named type). Container bindings
	// are static by construction and never emitted as receivers.
	container string
	keyQ      string
	keyT      string
	elemQ     string
	elemT     string
	// PVIZ-217 (PASS-81): an encoded symbolic static type (see ChainRef,
	// baseChain/chainStep). For kind "derived" it is the binding itself --
	// the static type of the value (`fl.List`, `ctxt.ImportDir(...)`, a
	// range/element of either); with chainDyn that type is the value's but
	// not the variable's own (`x = s.f` with x's static type unknown), so it
	// does not survive weakening. For every other kind it is the VARIABLE's
	// own symbolic static type when that is not a named type (hasStatic):
	// e.g. "declared result of F" for `x := F()`, kept through reassignment
	// and merge/escape/loop weakening.
	chain    string
	chainDyn bool
	// isRecv marks the method receiver's own binding (PVIZ-217): its static
	// type roots chains (`t.items`, `t.Items()`), but a call on it is the
	// is_self_receiver CallRef's business, so it is never emitted itself.
	isRecv bool
	// PVIZ-234 (PASS-91): kind "localtype" -- the name denotes a
	// function-local type: localID is its LocalTypeRef identity, or (alias
	// of a named type, localID "") declQualifier.declTypeSimple is the
	// aliased type. Kind "typeparam" -- a type parameter of the enclosing
	// generic function or receiver. Neither is a value: they only shadow
	// package-level names and are never emitted.
	localID string
}

// isTypeName reports whether b binds a type name, not a value (PVIZ-234).
func (b goBinding) isTypeName() bool { return b.kind == "localtype" || b.kind == "typeparam" }

// staticOnly is the binding that carries only b's static declared type (a
// "typed" binding of that type, or the container itself), or ok=false if b
// has none.
func (b goBinding) staticOnly() (goBinding, bool) {
	if b.kind == "container" || (b.kind == "pkgvar" && b.varIsStatic) || b.isTypeName() {
		return b, true
	}
	if b.hasStatic {
		return goBinding{
			kind: "typed", declQualifier: b.staticQualifier, declTypeSimple: b.staticTypeSimple,
			hasStatic: true, staticQualifier: b.staticQualifier, staticTypeSimple: b.staticTypeSimple,
			isRecv: b.isRecv,
		}, true
	}
	if b.kind == "derived" {
		if b.chainDyn {
			return goBinding{}, false
		}
		return b, true
	}
	if b.chain != "" {
		// PVIZ-217: the variable's symbolic static type.
		return goBinding{kind: "derived", chain: b.chain}, true
	}
	return goBinding{}, false
}

// staticKey identifies the static type staticOnly keeps ("" = none, or a
// container, which merges only on exact agreement).
func (b goBinding) staticKey() string {
	sb, ok := b.staticOnly()
	if !ok {
		return ""
	}
	switch sb.kind {
	case "localtype", "typeparam":
		return "T|" + sb.kind + "|" + sb.localID + "|" + sb.declQualifier + "|" + sb.declTypeSimple
	case "typed":
		return "N|" + sb.declQualifier + "|" + sb.declTypeSimple
	case "pkgvar":
		return "V|" + sb.varQualifier + "|" + sb.varName
	case "derived":
		return "C|" + sb.chain
	}
	return ""
}

// typeChain is the encoded static type of the VALUE a binding holds, for
// deriving further static types from it (PVIZ-217): a field, a method
// result, an element. A non-interface variable's dynamic type is its static
// type, and a method has one declared signature on every type of a method
// set, so the exact dynamic type of a typed binding is used when known.
func (b goBinding) typeChain() string {
	switch {
	case b.isTypeName():
		return "" // a type, not a value
	case b.kind == "derived":
		return b.chain
	case b.hasStatic:
		return baseChain("typed", b.staticQualifier, b.staticTypeSimple, 0, 0)
	case b.kind == "typed":
		return baseChain("typed", b.declQualifier, b.declTypeSimple, 0, 0)
	case b.kind == "pkgvar":
		return baseChain("package_var", b.varQualifier, b.varName, 0, 0)
	case b.kind == "container":
		return b.chain // PVIZ-234: its rendered type ("" when not renderable)
	case b.kind == "producer":
		// The value is the producer's result, whatever x's own static type.
		return baseChain("result", b.qualifier, b.funcName, b.resultIndex, b.resultCount)
	}
	return b.chain
}

const maxChainSteps = 8

// baseChain encodes a ChainRef base (see ChainRef); "" for no name.
func baseChain(base, q, name string, idx, cnt int) string {
	if name == "" || name == "_" {
		return ""
	}
	return base + "|" + q + "|" + name + "|" + strconv.Itoa(idx) + "|" + strconv.Itoa(cnt) + "|"
}

// chainStep appends one step to an encoded chain ("" stays ""; at most
// maxChainSteps steps).
func chainStep(c, step string) string {
	if c == "" {
		return ""
	}
	tail := c[strings.LastIndex(c, "|")+1:]
	if tail == "" {
		return c + step
	}
	if strings.Count(tail, ";")+1 >= maxChainSteps {
		return ""
	}
	return c + ";" + step
}

func chainRefOf(c string) *ChainRef {
	parts := strings.SplitN(c, "|", 6)
	if len(parts) != 6 || parts[2] == "" {
		return nil
	}
	idx, _ := strconv.Atoi(parts[3])
	cnt, _ := strconv.Atoi(parts[4])
	ref := &ChainRef{Base: parts[0], Qualifier: parts[1], Name: parts[2], ResultIndex: idx, ResultCount: cnt}
	if parts[5] != "" {
		ref.Steps = strings.Split(parts[5], ";")
	}
	return ref
}

// isImportQualifier reports whether name denotes one of the file's imports
// at this point (not shadowed by a local declaration or binding).
func isImportQualifier(name string, env map[string]goBinding, ctx *goWalkCtx) bool {
	if !ctx.importNames[name] || ctx.isLocal(name) {
		return false
	}
	_, bound := env[name]
	return !bound
}

// staticChainOfExpr is the encoded static type of an expression built from
// declarations only (PVIZ-217): a bound local's type, a package-level
// variable, a field selector, a call's declared result (top-level function
// or method), an index/receive element, a dereference or a composite
// literal of a named type; "" when not established.
func staticChainOfExpr(e ast.Expr, env map[string]goBinding, ctx *goWalkCtx, depth int) string {
	if depth > maxChainSteps {
		return ""
	}
	e = unparen(e)
	if b, ok := singleValueTypeOf(e, env); ok {
		return b.typeChain()
	}
	switch x := e.(type) {
	case *ast.Ident:
		if b, bound := env[x.Name]; bound {
			return b.typeChain()
		}
		if q, n, ok := packageVarRef(x, env, ctx); ok {
			return baseChain("package_var", q, n, 0, 0)
		}
	case *ast.SelectorExpr:
		if x.Sel == nil || x.Sel.Name == "" {
			return ""
		}
		if q, n, ok := packageVarRef(x, env, ctx); ok {
			return baseChain("package_var", q, n, 0, 0)
		}
		if id, isIdent := x.X.(*ast.Ident); isIdent && isImportQualifier(id.Name, env, ctx) {
			return ""
		}
		return chainStep(staticChainOfExpr(x.X, env, ctx, depth+1), "f."+x.Sel.Name)
	case *ast.CallExpr:
		return callResultChain(x, 0, 0, env, ctx, depth+1)
	case *ast.IndexExpr:
		return chainStep(staticChainOfExpr(x.X, env, ctx, depth+1), "ix")
	case *ast.UnaryExpr:
		if x.Op == token.ARROW {
			return chainStep(staticChainOfExpr(x.X, env, ctx, depth+1), "rc")
		}
		if b, ok := compositeBindingOf(x, env); ok {
			return b.typeChain()
		}
		if x.Op == token.AND {
			// PVIZ-234: `&x` -- pointers are transparent to member lookup.
			return staticChainOfExpr(x.X, env, ctx, depth+1)
		}
	case *ast.StarExpr:
		return staticChainOfExpr(x.X, env, ctx, depth+1)
	case *ast.CompositeLit:
		if b, ok := compositeBindingOf(x, env); ok {
			return b.typeChain()
		}
	case *ast.FuncLit:
		if b, ok := funcTypeBinding(x.Type, env); ok {
			return b.chain
		}
	case *ast.TypeAssertExpr:
		if x.Type != nil && identName(x.Type) != "nil" {
			if b, ok := typeBindingOf(x.Type, env); ok {
				return b.typeChain()
			}
		}
	}
	return ""
}

// callResultChain is the encoded static type of declared result idx of cnt
// (cnt 0: the single-value form) of a call: a top-level function `F()` /
// `pkg.F()` (base "result") or a method `x.M()` on any expression with an
// established static type (step "m.M.idx.cnt"). A call through a local
// function value, a generic instantiation or anything else gives "".
func callResultChain(call *ast.CallExpr, idx, cnt int, env map[string]goBinding, ctx *goWalkCtx, depth int) string {
	switch fn := unparen(call.Fun).(type) {
	case *ast.Ident:
		if fn.Name == "" {
			return ""
		}
		if b, bound := env[fn.Name]; bound {
			// PVIZ-234: a call through a func-typed local (step "c": result
			// idx of cnt of that value's func type); "" for a conversion to
			// a local type / type parameter.
			return chainStep(b.typeChain(), "c."+strconv.Itoa(idx)+"."+strconv.Itoa(cnt))
		}
		if ctx.isLocal(fn.Name) {
			return ""
		}
		return baseChain("result", "", fn.Name, idx, cnt)
	case *ast.SelectorExpr:
		if fn.Sel == nil || fn.Sel.Name == "" {
			return ""
		}
		if id, isIdent := fn.X.(*ast.Ident); isIdent && isImportQualifier(id.Name, env, ctx) {
			return baseChain("result", id.Name, fn.Sel.Name, idx, cnt)
		}
		return chainStep(staticChainOfExpr(fn.X, env, ctx, depth+1),
			"m."+fn.Sel.Name+"."+strconv.Itoa(idx)+"."+strconv.Itoa(cnt))
	}
	return ""
}

// assignedBinding is variable x's binding after a plain `x = v` whose value
// binding is (nb, ok), given x's binding before it (old, hadOld): the
// value's binding, carrying x's own static type -- named (PVIZ-103) or
// symbolic (PVIZ-217) -- or, without an established value binding, that
// static type alone. PVIZ-234 (PASS-91): when x's own static type is not
// known, v's static type is NOT copied onto x (x's may be wider, e.g. an
// interface): the binding is then dynamic-only and does not survive a
// merge, loop or escape weakening. The PVIZ-103 static copy thus only ever
// happens between identical static types -- x's own, or `x := v`'s.
func assignedBinding(nb goBinding, ok bool, old goBinding, hadOld bool) (goBinding, bool) {
	if ok && nb.kind == "pkgvar" {
		nb.varIsStatic = false // x's static type is its own
	}
	if ok && nb.kind == "container" && hadOld && old.kind != "container" {
		ok = false // x has its own (named) static type; keep only that.
	}
	sb, sOk := goBinding{}, false
	if hadOld {
		sb, sOk = old.staticOnly()
	}
	if !ok {
		return sb, sOk
	}
	if nb.kind == "derived" {
		if sOk {
			return sb, true
		}
		nb.chainDyn = true
		return nb, true
	}
	switch {
	case sOk && old.hasStatic:
		nb = nb.withStatic(old.staticQualifier, old.staticTypeSimple)
		nb.chain = ""
	case sOk && sb.kind == "derived":
		nb.hasStatic, nb.chain = false, sb.chain
	case sOk && sb.kind == "pkgvar":
		nb.hasStatic, nb.chain = false, baseChain("package_var", sb.varQualifier, sb.varName, 0, 0)
	case sOk && sb.isTypeName():
		return goBinding{}, false // not a variable (does not compile)
	case sOk && sb.kind == "container":
		// x's own container type (PVIZ-234): a container value keeps x's
		// rendered type; any other value (a call result, ...) carries
		// nothing a container binding uses, so x keeps its static type.
		if nb.kind != "container" {
			return sb, true
		}
		nb.chain = sb.chain
	default:
		// x's static type is unknown: v's value binding only (PVIZ-234).
		nb.hasStatic, nb.staticQualifier, nb.staticTypeSimple = false, "", ""
		nb.chain = ""
		if nb.kind == "pkgvar" {
			nb.varIsStatic = false
		}
	}
	return nb, true
}

// typedStatic is the exact static binding of named type q.t.
func typedStatic(q, t string) goBinding {
	return goBinding{kind: "typed", declQualifier: q, declTypeSimple: t}.withStatic(q, t)
}

// typeBindingOf is the static binding of a declared type expression in
// scope env (PVIZ-234, PASS-91): a (pointer to a) named type `T` /
// `q.T` -- also a generic instantiation `T[A]` / `q.T[A, B]`, whose members
// are looked up on the generic type (the resolver never types a member
// naming a type parameter) -- or, for a name env binds as a local type,
// that local type (a "derived" chain with base "local_type") or the named
// type it aliases. ok=false for a type parameter, a value name, a shadowed
// qualifier and every unnamed shape -- never a guess.
func typeBindingOf(expr ast.Expr, env map[string]goBinding) (goBinding, bool) {
	e := unparen(expr)
	if st, isStar := e.(*ast.StarExpr); isStar {
		e = unparen(st.X)
	}
	switch t := e.(type) {
	case *ast.IndexExpr:
		e = t.X
	case *ast.IndexListExpr:
		e = t.X
	}
	switch t := e.(type) {
	case *ast.Ident:
		if t.Name == "" || t.Name == "_" {
			return goBinding{}, false
		}
		if b, bound := env[t.Name]; bound {
			if b.kind != "localtype" {
				return goBinding{}, false
			}
			if b.localID != "" {
				return goBinding{kind: "derived", chain: baseChain("local_type", "", b.localID, 0, 0)}, true
			}
			return typedStatic(b.declQualifier, b.declTypeSimple), true
		}
		return typedStatic("", t.Name), true
	case *ast.SelectorExpr:
		id, isIdent := t.X.(*ast.Ident)
		if !isIdent || id.Name == "" || t.Sel == nil || t.Sel.Name == "" {
			return goBinding{}, false
		}
		if _, shadowed := env[id.Name]; shadowed {
			return goBinding{}, false
		}
		return typedStatic(id.Name, t.Sel.Name), true
	}
	return goBinding{}, false
}

// compositeBindingOf is the dynamic binding of a composite literal value
// `T{...}` / `&T{...}` (PVIZ-042) of a type typeBindingOf accepts: a
// "typed" binding of the literal's named type WITHOUT a static type (`:=`
// adds it), or the static local-type chain (PVIZ-234).
func compositeBindingOf(expr ast.Expr, env map[string]goBinding) (goBinding, bool) {
	e := unparen(expr)
	if u, isUnary := e.(*ast.UnaryExpr); isUnary && u.Op == token.AND {
		e = unparen(u.X)
	}
	lit, isLit := e.(*ast.CompositeLit)
	if !isLit || lit.Type == nil {
		return goBinding{}, false
	}
	b, ok := typeBindingOf(lit.Type, env)
	if !ok {
		return goBinding{}, false
	}
	if b.kind == "typed" {
		return goBinding{kind: "typed", declQualifier: b.declQualifier, declTypeSimple: b.declTypeSimple}, true
	}
	return b, true
}

// funcTypeBinding is the static binding of a func-typed declaration (a
// parameter / `var f func() *T`) or function literal (PVIZ-234): a
// "derived" chain with base "type_text" whose name is the rendered
// signature, so `f()` results can be typed (step "c"); ok=false when expr
// is not a func type or its signature is not renderable in scope env.
func funcTypeBinding(expr ast.Expr, env map[string]goBinding) (goBinding, bool) {
	ft, isFunc := unparen(expr).(*ast.FuncType)
	if !isFunc {
		return goBinding{}, false
	}
	text, ok := renderTypeEnv(ft, nil, env)
	if !ok {
		return goBinding{}, false
	}
	if c := baseChain("type_text", "", text, 0, 0); c != "" {
		return goBinding{kind: "derived", chain: c}, true
	}
	return goBinding{}, false
}

// typeParamNames lists the names of a type parameter list.
func typeParamNames(fl *ast.FieldList) []string {
	var out []string
	if fl == nil {
		return out
	}
	for _, f := range fl.List {
		for _, nm := range f.Names {
			if nm != nil && nm.Name != "" && nm.Name != "_" {
				out = append(out, nm.Name)
			}
		}
	}
	return out
}

// recvTypeParamNames lists the type parameter names of a generic method
// receiver (`func (s *Stack[K, V]) ...` -> K, V).
func recvTypeParamNames(recv *ast.FieldList) []string {
	var out []string
	if recv == nil || len(recv.List) == 0 {
		return out
	}
	e := unparen(recv.List[0].Type)
	if st, isStar := e.(*ast.StarExpr); isStar {
		e = unparen(st.X)
	}
	var idx []ast.Expr
	switch t := e.(type) {
	case *ast.IndexExpr:
		idx = []ast.Expr{t.Index}
	case *ast.IndexListExpr:
		idx = t.Indices
	}
	for _, x := range idx {
		if id, isIdent := x.(*ast.Ident); isIdent && id.Name != "" && id.Name != "_" {
			out = append(out, id.Name)
		}
	}
	return out
}

// seedTypeParams binds every type parameter name of a generic function or
// receiver as kind "typeparam" (PVIZ-234): `x T` is then never typed as a
// package-level type T.
func seedTypeParams(env map[string]goBinding, names []string) {
	for _, n := range names {
		env[n] = goBinding{kind: "typeparam"}
	}
}

// maxReceiverText bounds the Qualifier text of a non-identifier receiver.
const maxReceiverText = 120

// receiverExprText is the Qualifier of a non-identifier method_call
// receiver (PVIZ-234): go/types ExprString, cut at a rune boundary.
func receiverExprText(e ast.Expr) string {
	s := types.ExprString(e)
	for len(s) > maxReceiverText {
		_, size := utf8.DecodeLastRuneInString(s)
		s = s[:len(s)-size]
	}
	return s
}

// staticEnvView is env with every escaped name (ctx.escaped) seen only
// through its static type -- the view a receiver expression that is not a
// bare identifier is evaluated in (PVIZ-234).
func staticEnvView(env map[string]goBinding, ctx *goWalkCtx) map[string]goBinding {
	var view map[string]goBinding
	for name, b := range env {
		if !ctx.escaped[name] {
			continue
		}
		if view == nil {
			view = cloneGoEnv(env)
		}
		if sb, ok := b.staticOnly(); ok {
			view[name] = sb
		} else {
			delete(view, name)
		}
	}
	if view == nil {
		return env
	}
	return view
}

// containerTypeOf returns the container binding of a type expression
// `[]T`, `[N]T`, `map[K]V`, `chan T` (any direction), with T/K/V
// recorded only when they are (pointers to) named types; ok=false for any
// other expression.
func containerTypeOf(expr ast.Expr, env map[string]goBinding) (goBinding, bool) {
	b, ok := containerShapeOf(expr, env)
	if ok {
		// PVIZ-234 (PASS-91): the container's own rendered type (in scope)
		// lets chains reach elements that are not package-level named
		// types (`[]posBinding`, `[][]*T`, `map[K][]V`).
		if text, rendered := renderTypeEnv(expr, nil, env); rendered {
			b.chain = baseChain("type_text", "", text, 0, 0)
		}
	}
	return b, ok
}

// containerShapeOf is containerTypeOf without the rendered chain.
func containerShapeOf(expr ast.Expr, env map[string]goBinding) (goBinding, bool) {
	named := func(e ast.Expr) (string, string) {
		// PVIZ-234: in scope env (a local type / type parameter element is
		// not a package-level named type).
		if b, ok := typeBindingOf(e, env); ok && b.kind == "typed" {
			return b.declQualifier, b.declTypeSimple
		}
		return "", ""
	}
	switch t := expr.(type) {
	case *ast.ArrayType:
		kind := "slice"
		if t.Len != nil {
			if _, isEllipsis := t.Len.(*ast.Ellipsis); !isEllipsis {
				kind = "array"
			}
		}
		q, n := named(t.Elt)
		return goBinding{kind: "container", container: kind, elemQ: q, elemT: n}, true
	case *ast.MapType:
		kq, kn := named(t.Key)
		vq, vn := named(t.Value)
		return goBinding{kind: "container", container: "map", keyQ: kq, keyT: kn, elemQ: vq, elemT: vn}, true
	case *ast.ChanType:
		q, n := named(t.Value)
		return goBinding{kind: "container", container: "chan", elemQ: q, elemT: n}, true
	}
	return goBinding{}, false
}

// containerValueOf returns the container binding established by a value
// expression: a container composite literal `[]T{...}` / `map[K]V{...}`
// or `make(<container type>, ...)` (only when `make` is not shadowed).
func containerValueOf(rhs ast.Expr, env map[string]goBinding, ctx *goWalkCtx) (goBinding, bool) {
	switch v := rhs.(type) {
	case *ast.CompositeLit:
		if v.Type != nil {
			return containerTypeOf(v.Type, env)
		}
	case *ast.CallExpr:
		if id, isIdent := v.Fun.(*ast.Ident); isIdent && id.Name == "make" && len(v.Args) >= 1 && !ctx.isLocal("make") && !ctx.pkgNames["make"] {
			return containerTypeOf(v.Args[0], env)
		}
	}
	return goBinding{}, false
}

// elemBinding is the static binding of one element (`xs[i]`, `<-ch`,
// range value) or, with key, one map key / range key of container c.
func elemBinding(c goBinding, key bool) (goBinding, bool) {
	if c.kind != "container" {
		return goBinding{}, false
	}
	if key {
		if c.container == "map" && c.keyT != "" {
			return typedStatic(c.keyQ, c.keyT), true
		}
		if c.container == "chan" && c.elemT != "" {
			return typedStatic(c.elemQ, c.elemT), true
		}
		return goBinding{}, false
	}
	if c.container == "chan" || c.elemT == "" {
		return goBinding{}, false
	}
	return typedStatic(c.elemQ, c.elemT), true
}

func (b goBinding) withStatic(q, t string) goBinding {
	b.hasStatic, b.staticQualifier, b.staticTypeSimple = true, q, t
	return b
}

// declaredTypeOf extracts (qualifier, typeSimple) from a `var`/parameter
// type expression if (and only if) it is a bare named type, a pointer to
// one, a package-qualified type, or a pointer to one -- e.g. `Store`,
// `*Store`, `pkg.Store`, `*pkg.Store`. Returns ok=false for anything else
// (interfaces written as inline `interface{...}`, slices/maps/arrays,
// generics, function types, etc.) -- never a guess.
func declaredTypeOf(expr ast.Expr) (qualifier string, typeSimple string, ok bool) {
	e := expr
	if u, isStar := expr.(*ast.StarExpr); isStar {
		e = u.X
	}
	switch t := e.(type) {
	case *ast.Ident:
		if t.Name == "" {
			return "", "", false
		}
		return "", t.Name, true
	case *ast.SelectorExpr:
		if id, isIdent := t.X.(*ast.Ident); isIdent && t.Sel != nil && id.Name != "" && t.Sel.Name != "" {
			return id.Name, t.Sel.Name, true
		}
	}
	return "", "", false
}

func cloneGoEnv(env map[string]goBinding) map[string]goBinding {
	out := make(map[string]goBinding, len(env))
	for k, v := range env {
		out[k] = v
	}
	return out
}

func replaceGoEnv(env, with map[string]goBinding) {
	for k := range env {
		delete(env, k)
	}
	for k, v := range with {
		env[k] = v
	}
}

// goWalkCtx is the per-function (or per-function-literal) context of the
// receiver-binding walk. escaped holds every name assigned inside any
// function literal of the enclosing function, or whose address is taken
// (`&name`): such a variable may be rebound at any time (by the closure, or
// through the pointer), so for those names only their static declared type
// is trusted, never a dynamic (producer / composite-literal) binding. Inside
// a function literal it also holds every captured name (PVIZ-155). closure
// is the synthetic closure identity of the body being walked ("" for the
// named function itself) and paths the per-FuncDecl closurePaths table.
type goWalkCtx struct {
	fset       *token.FileSet
	callerName string
	callerRecv string
	closure    string
	paths      map[*ast.FuncLit]string
	escaped    map[string]bool
	out        *[]ReceiverBindRef
	// PVIZ-200: every name declared anywhere in the function (and, inside
	// a function literal, in the enclosing functions): such a name never
	// denotes a package-level variable. importNames are the file's import
	// qualifiers; pkgNames the file's own top-level non-variable names
	// (funcs, types, consts) plus predeclared function names a call shape
	// relies on (`make`) when the file redeclares them.
	locals      map[string]bool
	importNames map[string]bool
	pkgNames    map[string]bool
	// PVIZ-234 (PASS-91): the file's local type identities (see
	// localTypeIDs) and the LocalTypeRef records collected so far (shared by
	// every walk of the file, each declaration recorded once).
	localIDs *localTypeTable
}

// localTypeTable holds a file's function-local type identities and records.
type localTypeTable struct {
	ids  map[*ast.TypeSpec]string
	ord  map[string]int
	refs []LocalTypeRef
	seen map[string]bool
}

// localTypeIDs numbers every type spec declared inside a function body or
// a package-level initializer's function literal, in source order:
// `<local#N:Name>`.
func localTypeIDs(file *ast.File) *localTypeTable {
	t := &localTypeTable{ids: map[*ast.TypeSpec]string{}, ord: map[string]int{}, seen: map[string]bool{}}
	visit := func(n ast.Node) {
		ast.Inspect(n, func(m ast.Node) bool {
			ds, isDecl := m.(*ast.DeclStmt)
			if !isDecl {
				return true
			}
			if gd, ok := ds.Decl.(*ast.GenDecl); ok && gd.Tok == token.TYPE {
				for _, spec := range gd.Specs {
					if ts, ok := spec.(*ast.TypeSpec); ok && ts.Name != nil && ts.Name.Name != "" && ts.Name.Name != "_" {
						n := len(t.ids) + 1
						id := "<local#" + strconv.Itoa(n) + ":" + ts.Name.Name + ">"
						t.ids[ts], t.ord[id] = id, n
					}
				}
			}
			return true
		})
	}
	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			if d.Body != nil {
				visit(d.Body)
			}
		case *ast.GenDecl:
			if d.Tok == token.VAR || d.Tok == token.CONST {
				for _, spec := range d.Specs {
					if vs, ok := spec.(*ast.ValueSpec); ok {
						for _, v := range vs.Values {
							visit(v)
						}
					}
				}
			}
		}
	}
	return t
}

// declareLocalType binds a function-local type declaration in env
// (PVIZ-234, PASS-91) and records its LocalTypeRef: an alias of a named
// type (`type A = pkg.T`, `type A = L`) binds as that type; any other
// declaration -- a defined type, or an alias of an unnamed type, which IS
// that type -- gets its own identity, bound BEFORE its shape is rendered
// (a defined type may refer to itself).
func declareLocalType(ts *ast.TypeSpec, env map[string]goBinding, ctx *goWalkCtx) {
	if ts.Name == nil || ts.Name.Name == "" || ts.Name.Name == "_" {
		return
	}
	name := ts.Name.Name
	if ts.Assign.IsValid() {
		if tb, ok := typeBindingOf(ts.Type, env); ok {
			if tb.kind == "typed" {
				env[name] = goBinding{kind: "localtype", declQualifier: tb.declQualifier, declTypeSimple: tb.declTypeSimple}
				return
			}
			if target, bound := env[identName(unparen(ts.Type))]; bound && target.kind == "localtype" {
				env[name] = target
				return
			}
		}
		switch unparen(ts.Type).(type) {
		case *ast.Ident, *ast.SelectorExpr, *ast.StarExpr, *ast.IndexExpr, *ast.IndexListExpr:
			// An alias of a type parameter / unknown name / pointer: no
			// identity of its own and nothing known.
			env[name] = goBinding{kind: "typeparam"}
			return
		}
	}
	id := ""
	if ctx.localIDs != nil {
		id = ctx.localIDs.ids[ts]
	}
	if id == "" {
		env[name] = goBinding{kind: "typeparam"} // shadows, typed as nothing
		return
	}
	env[name] = goBinding{kind: "localtype", localID: id}
	if ctx.localIDs.seen[id] {
		return
	}
	ctx.localIDs.seen[id] = true
	ln, _ := posLineCol(ctx.fset, ts.Pos())
	ref := LocalTypeRef{ID: id, Name: name, CallerName: ctx.callerName, CallerRecv: ctx.callerRecv, Closure: ctx.closure, Line: ln}
	switch t := unparen(ts.Type).(type) {
	case *ast.StructType:
		ref.Kind = "struct"
		if t.Fields != nil {
			for _, f := range t.Fields.List {
				text, _ := renderTypeEnv(f.Type, nil, env)
				if len(f.Names) == 0 {
					er := embedRefOf(f.Type)
					base := unparen(f.Type)
					if st, isStar := base.(*ast.StarExpr); isStar {
						base = unparen(st.X)
					}
					if id, isIdent := base.(*ast.Ident); isIdent {
						if _, bound := env[id.Name]; bound {
							er.Local = true // a local type / unknown name: members not modeled
						}
					}
					ref.Embeds = append(ref.Embeds, er)
					if er.Ok {
						ref.Fields = append(ref.Fields, FieldTypeRef{Name: er.Name, Type: text, Embedded: true})
					}
					continue
				}
				for _, nm := range f.Names {
					if nm != nil && nm.Name != "" {
						ref.Fields = append(ref.Fields, FieldTypeRef{Name: nm.Name, Type: text})
					}
				}
			}
		}
	case *ast.InterfaceType:
		ref.Kind = "interface"
	default:
		ref.Kind = "other"
		ref.Underlying, _ = renderTypeEnv(ts.Type, nil, env)
	}
	ctx.localIDs.refs = append(ctx.localIDs.refs, ref)
}

func (c *goWalkCtx) isLocal(name string) bool { return c.locals[name] }
