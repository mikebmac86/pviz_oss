// SPDX-License-Identifier: AGPL-3.0-only
// tools/goextract/model.go: part of package main (see main.go).
package main


type Request struct {
	Files          []string `json:"files"`
	IncludeDocs    bool     `json:"include_docs"`
	IncludeImports bool     `json:"include_imports"`
	IncludeBuild   bool     `json:"include_build"`
	// IndexPackages (PVIZ-079, PASS-63): package directories OUTSIDE the
	// scanned tree (installed GOROOT standard library, repository vendor
	// directory, local module cache) whose declarations the external-symbol
	// provider needs. Chosen by the trusted Python side; see PkgIndexReq.
	IndexPackages []PkgIndexReq `json:"index_packages,omitempty"`
	// ReportEnv asks for the helper's own runtime GOROOT/GOOS/GOARCH.
	ReportEnv bool `json:"report_env,omitempty"`
}

type ImportRec struct {
	Path string `json:"path"`
	Name string `json:"name"` // "", "_", ".", or alias identifier
	Line int    `json:"line,omitempty"`
	Col  int    `json:"col,omitempty"`
}

type SymbolRec struct {
	Name     string `json:"name"`
	Kind     string `json:"kind"` // type|func|method|var|const
	Exported bool   `json:"exported"`
	Line     int    `json:"line,omitempty"`
	Col      int    `json:"col,omitempty"`
	Doc      string `json:"doc,omitempty"`
	Recv     string `json:"recv,omitempty"`      // for methods
	RecvPtr  bool   `json:"recv_ptr,omitempty"`  // for methods
	TypeKind string `json:"type_kind,omitempty"` // struct|interface|alias|other (for types)
}

type BuildRec struct {
	GoBuild string   `json:"go_build,omitempty"`
	Plus    []string `json:"plus_build,omitempty"`
}

// SelectorRef captures a cross-package-qualified reference (`qualifier.Name`).
// Only qualifier-based (selector) references are extracted at this layer:
// Go's node granularity is per-package, so an unqualified reference always
// targets the same package (a self-edge) and carries no graph-level signal.
// Resolving `qualifier` to an internal package import path, and confirming
// `Name` against that package's known exports, happens downstream in Python
// where project-wide package/export indexes are available.
type SelectorRef struct {
	Qualifier string `json:"qualifier"`
	Name      string `json:"name"`
	Line      int    `json:"line,omitempty"`
}

// EmbedLocalRef is PVIZ-063's same-package struct-embedding counterpart to
// RefsEmbed (which only covers package-qualified `pkg.Type` anonymous
// fields -- see baseSelector's doc comment: unqualified identifiers are
// intentionally out of scope there). An anonymous struct field with a bare
// identifier type is exact, structural, same-package embedding evidence --
// never a name-based guess.
type EmbedLocalRef struct {
	Owner        string `json:"owner"`
	ParentSimple string `json:"parent_simple"`
	IsPointer    bool   `json:"is_pointer,omitempty"`
	Line         int    `json:"line,omitempty"`
}

// InterfaceMethodRef is PVIZ-063's interface-declaration-ownership evidence:
// one record per method directly declared in an interface's own method set
// (embedded/anonymous interface members inside another interface are not
// expanded here -- bounded to direct declarations only, matching this
// pass's charter).
type InterfaceMethodRef struct {
	Interface string `json:"interface"`
	Method    string `json:"method"`
	Line      int    `json:"line,omitempty"`
}

type ParsedFile struct {
	ParseStatus  string        `json:"parse_status"` // ok|error
	ErrorSnippet string        `json:"error_snippet,omitempty"`
	Package      string        `json:"package,omitempty"`
	LocCode      int           `json:"loc_code,omitempty"`
	Classes      []string      `json:"classes,omitempty"`   // type names
	Functions    []string      `json:"functions,omitempty"` // funcs + receiver-qualified methods
	Globals      []string      `json:"globals,omitempty"`   // vars+consts (+init)
	AllExports   []string      `json:"all_exports,omitempty"`
	Imports      []ImportRec   `json:"imports,omitempty"`
	Symbols      []SymbolRec   `json:"symbols,omitempty"` // rich detail
	Build        *BuildRec     `json:"build,omitempty"`

	// PViz Pass 6 semantic evidence (selector-qualified only; see SelectorRef).
	RefsCall      []SelectorRef `json:"refs_call,omitempty"`      // pkg.Func(...) / recv.Method(...)
	RefsConstruct []SelectorRef `json:"refs_construct,omitempty"` // pkg.Type{...} / new(pkg.Type)
	RefsType      []SelectorRef `json:"refs_type,omitempty"`      // pkg.Type used as a field/param/return type
	RefsEmbed     []SelectorRef `json:"refs_embed,omitempty"`     // anonymous struct field of type pkg.Type

	// PVIZ-063 (PASS-24): same-package embedding + interface declaration evidence.
	EmbedsLocal      []EmbedLocalRef       `json:"embeds_local,omitempty"`
	InterfaceMethods []InterfaceMethodRef `json:"interface_methods,omitempty"`

	// PVIZ-077 (PASS-31): interface-satisfaction evidence (signatures, type
	// declarations, compile-time assertions) -- see FuncSigRef/TypeDeclRef.
	MethodSigs      []MethodSigRef      `json:"method_sigs,omitempty"`
	TypeDecls       []TypeDeclRef       `json:"type_decls,omitempty"`
	IfaceAssertions []IfaceAssertionRef `json:"iface_assertions,omitempty"`

	// PViz Pass 8 (PVIZ-036): caller-function-identified call evidence for the
	// canonical function-level call graph. Unlike SelectorRef (file-level,
	// qualifier-only), each CallRef records the enclosing function/method that
	// contains the call, so the PASS-7 Python resolver can classify call sites
	// at function granularity instead of package granularity. See CallRef doc
	// comment for the exact (bounded, false-edge-safe) cases captured.
	Calls []CallRef `json:"calls,omitempty"`

	// PVIZ-067 (PASS-19): structurally-proven factory/producer evidence --
	// see ProducerHint's doc comment.
	ProducerHints []ProducerHint `json:"producer_hints,omitempty"`

	// PVIZ-071 (PASS-21): receiver-binding evidence -- see ReceiverBindRef's
	// doc comment.
	ReceiverBinds []ReceiverBindRef `json:"receiver_binds,omitempty"`

	// PVIZ-200 (PASS-72): declared result types of top-level functions and
	// declared/composite-literal types of package-level variables -- the
	// static types the Python resolver joins `x, err := F()` / `v :=
	// pkgVar` receiver bindings against (see FuncResultRef / VarDeclRef).
	FuncResults []FuncResultRef `json:"func_results,omitempty"`
	VarDecls    []VarDeclRef    `json:"var_decls,omitempty"`

	// PVIZ-234 (PASS-91): function-local type declarations (see
	// LocalTypeRef), the type table of chains rooted at a local type.
	LocalTypes []LocalTypeRef `json:"local_types,omitempty"`

	// Phase 7 (2026-12-02): package-level string constants of the file, name -> text (folded `+` chains
	// included; a truncated text is left out).
	StringConsts map[string]string `json:"string_consts,omitempty"`
}

// LocalTypeRef is one function-local type declaration (PVIZ-234, PASS-91).
// ID is its file-unique synthetic identity `<local#N:Name>` (N: 1-based
// source-order ordinal among the file's local type specs); a chain base
// "local_type" and a rendered type token `{<local#N:Name>}` name it. Field
// and underlying texts are rendered in the declaration's own scope: a
// reference to another local type is its `{<local#M:...>}` token, and a
// shape naming a type parameter is not rendered (""). Kind follows
// TypeDeclRef (struct|interface|alias|other); an alias of an unnamed struct
// (`type b = struct{...}`) has Kind "alias" with its fields listed.
// Local types have no methods: members come from embedded fields only.
type LocalTypeRef struct {
	ID         string         `json:"id"`
	Name       string         `json:"name"`
	CallerName string         `json:"caller_name"`
	CallerRecv string         `json:"caller_recv,omitempty"`
	Closure    string         `json:"closure,omitempty"`
	Kind       string         `json:"kind"`
	Fields     []FieldTypeRef `json:"fields,omitempty"`
	Embeds     []TypeEmbedRef `json:"embeds,omitempty"`
	Underlying string         `json:"underlying,omitempty"`
	Line       int            `json:"line,omitempty"`
}

// FuncResultRef is one top-level (non-method) function declaration with
// its declared result types in order, one entry per result value (`(a, b
// *T)` is two entries). An entry is Ok only for a (pointer to a) named
// type, `T` / `q.T`; Generic functions are listed but never typed.
type FuncResultRef struct {
	Name    string         `json:"name"`
	Generic bool           `json:"generic,omitempty"`
	Results []TypeEmbedRef `json:"results"`
	// ResultTypes (PVIZ-217, PASS-81): every result value's type rendered
	// by renderGoType ("" when not renderable), so unnamed container results
	// (`[]*T`, `map[K]V`) can be typed too.
	ResultTypes []string `json:"result_types,omitempty"`
	Line        int      `json:"line,omitempty"`
	// TypeParams (PVIZ-234, PASS-91): a generic function's type parameter
	// names; a result naming one of them is never typed.
	TypeParams []string `json:"type_params,omitempty"`
}

// VarDeclRef is one package-level variable name. Type is its explicit
// declared type (Source "declared") or, without one, the type of its own
// composite-literal initializer `&T{...}` / `q.T{...}` (Source
// "composite"); otherwise Type.Ok is false (Source ""). Every name is
// listed so the resolver can count declarations (build-tag variants).
//
// PVIZ-217 (PASS-81): TypeText is the rendered declared type (or container
// composite-literal type) when it is not a plain named type (`[]*T`), and
// Chain the symbolic static type of any other initializer -- a call
// `var X = F()` / `var a, b = F()` (Source "chain"), a field or method
// result of another package-level variable, ... (see ChainRef). PVIZ-234
// (PASS-91): a function-literal initializer `var h = func() *T {...}` has
// its rendered signature as TypeText (Source "literal").
type VarDeclRef struct {
	Name     string       `json:"name"`
	Type     TypeEmbedRef `json:"type"`
	TypeText string       `json:"type_text,omitempty"`
	Chain    *ChainRef    `json:"chain,omitempty"`
	Source   string       `json:"source,omitempty"`
	Line     int          `json:"line,omitempty"`
}

// ChainRef names a static type symbolically (PVIZ-217, PASS-81): the static
// type of a Base -- "typed" (the named type Qualifier.Name), "package_var"
// (the static type of package-level variable Qualifier.Name) or "result"
// (result ResultIndex of ResultCount, 0 = the single-value form, of the
// DECLARED result list of top-level function Qualifier.Name) -- followed by
// Steps, each mapping a static type to another:
//
//	"f.N"      the declared type of field N (Go's selector rule)
//	"m.N.i.n"  declared result i of n (n=0: single-value form) of method N
//	"ix"       the element type of an index expression (slice/array/map)
//	"rc"       the element type received from a channel
//	"rk"/"rv"  the type of the first/second `for k, v := range` variable
//
// The resolver evaluates a chain from declarations only (struct field
// types, declared function/method results, package-level variable static
// types); a chain never encodes a dynamic value. QualifierPath (external
// package index only) is the import path behind Qualifier.
type ChainRef struct {
	Base          string   `json:"base"`
	Qualifier     string   `json:"qualifier,omitempty"`
	QualifierPath string   `json:"qualifier_path,omitempty"`
	Name          string   `json:"name"`
	ResultIndex   int      `json:"result_index,omitempty"`
	ResultCount   int      `json:"result_count,omitempty"`
	Steps         []string `json:"steps,omitempty"`
}

// ReceiverBindRef identifies one `local.Method(...)` call site whose
// receiver local variable is, at that exact program point, statically and
// unambiguously known (via this file's own control flow only -- no
// cross-function/whole-program inference) to hold the result of exactly one
// call expression. It does NOT resolve or guess the produced TYPE -- that
// join against the already-built canonical producer index (PVIZ-067)
// happens entirely in Python (go_call_graph.py), per PVIZ-071 section 3's
// "no duplicate producer extraction" requirement. This struct only answers
// "what call produced the receiver's current value", a bounded syntactic
// fact:
//
//   - Direct assignment `x := f()` / `x := pkg.F()` / `var x = f()` records
//     (ProducerQualifier, ProducerFunc) = (qualifier-or-empty, func-name).
//   - Simple alias `y := x` (RHS is a bare identifier already bound) copies
//     x's current binding to y.
//   - Reassignment (`x = ...`) replaces x's binding (sequential flow).
//     Compound assignment (`x += ...`) leaves it unchanged.
//   - Any other RHS shape (binary expr, call result of an unbound/unknown
//     call, multi-value assignment, etc.) clears the binding for that
//     variable at that point -- except that a variable's STATIC declared
//     type (`var x T`, `var x T = ...`, a parameter, `x := T{...}`) is kept
//     as a typed binding (PVIZ-103, PASS-44): Go never changes a variable's
//     static type.
//   - Every receiver call anywhere inside a statement's expressions is
//     emitted (PVIZ-127, PASS-44): operands, call arguments, composite
//     literal values, conditions, `switch` tags/cases, `range` operands,
//     `go`/`defer` calls, send statements. A name assigned inside any
//     function literal of the function, or whose address is taken
//     (including inside a function literal), keeps only its static
//     declared type.
//   - Function literal bodies (PVIZ-155, PASS-58) are walked as their own
//     scope, attributed to the literal's synthetic closure identity
//     (CallRef.Closure). The body runs at an unknown time, so a captured
//     name is seen ONLY through its static declared type (never a dynamic
//     producer / composite-literal binding), even if the closure itself
//     reassigns it; the literal's own typed parameters and locals follow the
//     ordinary rules above. Nothing flows back out of a closure.
//   - Block scoping: names a block (`{}`, `if`/`for`/`switch` init, arm,
//     clause) declares never leak their binding to the enclosing scope.
//   - `if`/`else`: each arm is evaluated against an independent copy of the
//     entering environment; after the statement, a variable keeps its
//     binding only if every path that can reach the merge point agrees on
//     the exact same binding (agree-or-drop, PVIZ-071 section 10);
//     otherwise it keeps only its static declared type, if any.
//   - `for`/`range`: the condition, body and post statement see a name the
//     loop may rebind only through its static declared type (no
//     repeated-iteration aliasing is modeled), and so does code after the
//     loop. `for k, v := range x` variables (PVIZ-200, PASS-72) get the
//     static key/element type of x when x's own static type is a
//     slice/array/map/channel of a named type (a parameter, `var xs []T`,
//     `xs := []T{...}`, `make(...)`); otherwise they are never bound.
//   - `switch`/type switch/`select`: each clause is walked on its own copy;
//     afterwards a binding survives only if no clause changed it (else, as
//     for `if`, only its static type). A type switch's `v := x.(type)`
//     variable is bound (PVIZ-200) only in a clause listing exactly one
//     named type (`case *T:`), to that type; never in default/multi-type/
//     nil clauses.
//   - PVIZ-200 (PASS-72) static-type sources: a type assertion `x.(T)`
//     (also comma-ok `t, ok := x.(T)`), an element read `xs[i]` / `<-ch`
//     (also comma-ok) of a known container, each result of a multi-value
//     assignment `a, b := F()` (ProducerResultIndex/Count; typed later from
//     F's declared results only), and a package-level variable value
//     (`v := pkgVar`, `v := pkg.Var`, direct `pkgVar.M()`; BindKind
//     "package_var", typed from that variable's static type only). A name
//     declared anywhere in the function is never treated as package-level.
//
// Keyed by (CallerName, CallerRecv, Line, Qualifier, Method) so the Python
// resolver can join each entry back to the exact matching CallRef
// (kind="method_call") it already emits -- this is purely additive evidence
// alongside the existing `calls` list, never a replacement for it.
type ReceiverBindRef struct {
	CallerName        string `json:"caller_name"`
	CallerRecv        string `json:"caller_recv,omitempty"`
	// Closure: the same synthetic closure path as CallRef.Closure (PASS-58),
	// part of the join key.
	Closure           string `json:"closure,omitempty"`
	Line              int    `json:"line"`
	Qualifier         string `json:"qualifier"`
	Method            string `json:"method"`
	// BindKind distinguishes the structural proof source for this bound
	// receiver call site: "producer" (PVIZ-071 -- local/param holds the
	// result of exactly one identified producer-function call) or
	// "typed_local" (PVIZ-042 -- local/param has an explicit, exact
	// `var x T` / `var x *T` / parameter declared type, independent of any
	// producer call). Exactly one of the two field groups below is
	// populated per the value of BindKind.
	BindKind          string `json:"bind_kind,omitempty"`
	// MethodValue (FW-08, pass F02): the bound `q.M` is a method VALUE
	// passed as a call argument (GoArgRef kind selector, Line = the
	// argument's line), not a call; the call resolver never reads it.
	MethodValue       bool   `json:"method_value,omitempty"`
	ProducerQualifier string `json:"producer_qualifier,omitempty"`
	ProducerFunc      string `json:"producer_func,omitempty"`
	// DeclQualifier/DeclTypeSimple: the receiver's statically declared type
	// from its `var`/parameter declaration (never from name heuristics).
	// DeclQualifier is the package alias for an imported type (e.g. `pkg`
	// in `var s pkg.Store`), empty for a same-package type. For
	// BindKind="producer" they are optional and carry the variable's static
	// declared type (`var r I = f()`, PVIZ-103): the resolver falls back to
	// it only when the producer is not proven.
	DeclQualifier  string `json:"decl_qualifier,omitempty"`
	DeclTypeSimple string `json:"decl_type_simple,omitempty"`
	// PVIZ-200 (PASS-72): for BindKind="producer" from a multi-value
	// assignment `a, b := F()`, the receiver holds result number
	// ProducerResultIndex (0-based) of ProducerResultCount (>= 2; 0 = the
	// ordinary single-value form). The resolver types it ONLY from F's
	// declared result list of exactly that length.
	ProducerResultIndex int `json:"producer_result_index,omitempty"`
	ProducerResultCount int `json:"producer_result_count,omitempty"`
	// BindKind="package_var" (PVIZ-200): the receiver is the package-level
	// variable VarName (qualified by import VarQualifier, "" = own package)
	// or a local copy of it (`ctxt := build.Default`). Only that variable's
	// STATIC type (VarDeclRef / the external index) is ever used: a
	// package-level variable may be reassigned anywhere.
	VarQualifier string `json:"var_qualifier,omitempty"`
	VarName      string `json:"var_name,omitempty"`
	// PVIZ-217 (PASS-81): for BindKind="static_chain" the receiver's static
	// type IS Chain (a struct-field selector `fl.List`, a method result
	// `ctxt.ImportDir(...)`, a range/element of either, the declared
	// result type of a `:=` producer after merge/escape weakening, ...).
	// For the other kinds Chain, when present, is the variable's own
	// symbolic static type: the resolver falls back to it only when the
	// binding itself is not resolved.
	Chain *ChainRef `json:"chain,omitempty"`
}

// ProducerHint captures one function/method whose body structurally proves
// it constructs and returns exactly one concrete type on every reachable
// return (agree-or-drop). Go has no language-level constructor, so the
// proof is over composite literals (`Type{...}` / `&Type{...}`) returned
// directly or via a once-bound, never-reassigned local variable -- never a
// name-based `NewX` convention guess. Resolution of (Qualifier, TypeSimple)
// to a concrete (file, class) happens in Python (go_call_graph.py), reusing
// the same package-scoped import/symbol index already built for call
// resolution.
type ProducerHint struct {
	FuncName     string `json:"func_name"`
	Recv         string `json:"recv,omitempty"`
	TypeSimple   string `json:"type_simple"`
	Qualifier    string `json:"qualifier,omitempty"`
	IsPointer    bool   `json:"is_pointer"`
	EvidenceKind string `json:"evidence_kind"` // direct_return | local_constructed_return | branch_agreement
}

// CallRef captures one call expression together with the identity of the
// enclosing (caller) function/method. Two kinds are emitted:
//
//   - "call": the call expression's function is a bare identifier
//     (`Name(...)`). Covers same-package free-function calls, recursion, and
//     (harmlessly, since they will not match any declared function name)
//     builtins and type conversions `T(x)`.
//   - "method_call": the call expression's function is a selector
//     (`X.Name(...)`). `Qualifier` is `X`'s identifier text. `IsSelfReceiver`
//     is true only when `X` is lexically the enclosing method's own receiver
//     variable (e.g. `func (r *T) M() { r.Other() }`) -- the one receiver
//     case that is statically defensible without a full type checker,
//     deliberately mirroring PASS-7's Rust `self`/`Self` resolution pattern.
//     Any other selector base (a package qualifier, an arbitrary local
//     variable, a parameter) is left for the Python resolver to classify
//     conservatively (internal package qualifier / external import / else
//     UNRESOLVED) -- this parser layer never guesses a receiver's type.
//
// CallerRecv/CallerRecvPtr identify the enclosing method's own receiver type
// (empty for free functions), so the resolver can build a package-scoped
// (type, method-name) -> declaring-file index exactly like Rust's
// impl_methods table.
//
// Closure (PVIZ-045, PASS-58) is the synthetic identity of the innermost
// function literal containing the call, relative to the enclosing named
// FuncDecl (CallerName/CallerRecv): a "."-joined path of `<closure#N>`
// segments, N being the literal's 1-based source-order ordinal among the
// function literals directly nested in the same body (see closurePaths).
// Empty for a call made directly in the named function's body. Never a
// line number, so it is stable under unrelated edits elsewhere in the file.
type CallRef struct {
	CallerName     string `json:"caller_name"`
	CallerRecv     string `json:"caller_recv,omitempty"`
	CallerRecvPtr  bool   `json:"caller_recv_ptr,omitempty"`
	Closure        string `json:"closure,omitempty"`
	Kind           string `json:"kind"` // "call" | "method_call"
	Qualifier      string `json:"qualifier,omitempty"`
	Name           string `json:"name"`
	IsSelfReceiver bool   `json:"is_self_receiver,omitempty"`
	Line           int    `json:"line,omitempty"`
	// ReceiverExpr (PVIZ-234, PASS-91): the method_call receiver is not an
	// identifier (`s.f.M()`, `xs[i].M()`, `F().M()`, `x.(T).M()`, ...);
	// Qualifier is then the receiver expression's text (go/types
	// ExprString, at most maxReceiverText bytes), never a package alias.
	ReceiverExpr bool `json:"receiver_expr,omitempty"`
	// FW-08/FW-09 (campaign PVIZ-FRAMEWORK-20261020, pass F02): registration
	// evidence. Args summarizes the first maxCallArgs arguments (see
	// GoArgRef; ArgsTotal is the full count when it is larger). Col is the
	// column of the callee name token -- (Line, Col) identifies the call
	// within its file; it is emitted for calls with arguments, a call
	// receiver, or that are themselves a call's receiver. Recv summarizes a
	// receiver that is itself a call (`r.Group("/v1").GET(...)`, linked by
	// its Line/Col). AssignedTo is the single name of `x := call` / `var x =
	// call` when x is declared exactly once in the enclosing function and
	// never re-assigned, address-taken or redeclared in a nested literal.
	// Facts only: none of them change how a call is classified.
	Args       []GoArgRef `json:"args,omitempty"`
	ArgsTotal  int        `json:"args_total,omitempty"`
	Col        int        `json:"col,omitempty"`
	Recv       *GoArgRef  `json:"recv,omitempty"`
	AssignedTo string     `json:"assigned_to,omitempty"`
	// LocalFunc (accuracy overhaul, Go): for a bare call `f(..)` of a local
	// variable of the enclosing named function whose ONLY value is one
	// function literal of that function (`f := func(..) {..}`, or `var f
	// func(..)` then one `f = func(..) {..}`), the literal's closure path --
	// the call runs that literal. Never set for a variable also assigned
	// anything else, address-taken, or a parameter.
	LocalFunc string `json:"local_func,omitempty"`
	// LocalFuncs: the variable is the value of a `range` over a literal map /
	// slice of function literals -- one of these closure paths runs.
	LocalFuncs []string `json:"local_funcs,omitempty"`
	// ParamFunc: the called name is a parameter (or named result) of the
	// enclosing function or literal -- whatever its caller passed runs.
	ParamFunc bool `json:"param_func,omitempty"`
}

// GoArgRef is one bounded call-argument fact (FW-08 callable references,
// FW-09 literal arguments; pass F02). Kind:
//
//	string | int | float | char | imag   a basic literal; Value is the
//	                                     unquoted string (<= maxArgText
//	                                     bytes, Truncated beyond) or the
//	                                     literal text
//	bool | nil                           the predeclared identifiers (not
//	                                     declared in the function)
//	const_ref                            an identifier naming a constant
//	                                     with a basic-literal value: a
//	                                     package-level const of this file
//	                                     not declared in the function, or
//	                                     a function-local const declared
//	                                     exactly once; Name + Value
//	concat                               `a + b` string concatenation;
//	                                     Value renders literal/const parts,
//	                                     `{?}` for any other operand
//	                                     (Partial)
//	ident                                any other identifier; Local when
//	                                     it is declared anywhere in the
//	                                     enclosing function (never a
//	                                     package-level reference)
//	selector                             `q.Name` (function / method value,
//	                                     package member, field); Qualifier
//	                                     is q (or the expression text with
//	                                     ReceiverExpr), IsSelfReceiver as
//	                                     for CallRef
//	func_lit                             a function literal; Closure is its
//	                                     synthetic `<closure#N>` path (the
//	                                     CallRef.Closure spelling), Params
//	                                     its parameter names (in order,
//	                                     "_" for unnamed)
//	call                                 a call; Qualifier/Name of a plain
//	                                     or selector callee, Args depth 1
//	composite / addr_composite           `T{...}` / `&T{...}`; Type is the
//	                                     type text, Fields the keyed
//	                                     elements (<= maxCompositeFields,
//	                                     values depth 1)
//	other                                anything else (index, unary, ...);
//	                                     Value is its expression text
//	                                     (<= maxReceiverText bytes)
//
// Line is the argument's own line (a method-value selector's
// ReceiverBindRef uses it).
type GoArgRef struct {
	Index          int          `json:"index"`
	Kind           string       `json:"kind"`
	Value          string       `json:"value,omitempty"`
	Truncated      bool         `json:"truncated,omitempty"`
	Partial        bool         `json:"partial,omitempty"`
	Qualifier      string       `json:"qualifier,omitempty"`
	Name           string       `json:"name,omitempty"`
	ReceiverExpr   bool         `json:"receiver_expr,omitempty"`
	IsSelfReceiver bool         `json:"is_self_receiver,omitempty"`
	Local          bool         `json:"local,omitempty"`
	Closure        string       `json:"closure,omitempty"`
	Params         []string     `json:"params,omitempty"`
	Type           string       `json:"type,omitempty"`
	Fields         []GoFieldRef `json:"fields,omitempty"`
	Args           []GoArgRef   `json:"args,omitempty"`
	ArgsTotal      int          `json:"args_total,omitempty"`
	// Phase 7 (2026-12-02): the operands of a `concat`, left to right (literals, constants, selectors such as
	// another package's constant, "other"); absent when there are more than maxConcatParts.
	Parts []GoArgRef `json:"parts,omitempty"`
	Line           int          `json:"line,omitempty"`
	Col            int          `json:"col,omitempty"`
}

// GoFieldRef is one keyed element of a composite-literal argument.
type GoFieldRef struct {
	Key   string   `json:"key"`
	Value GoArgRef `json:"value"`
}

const (
	maxCallArgs        = 6
	maxArgText         = 256
	maxCompositeFields = 16
)

type Response struct {
	Version  string                 `json:"version"`
	Results  map[string]*ParsedFile `json:"results"`
	Packages map[string]*PkgIndex   `json:"packages,omitempty"`
	Env      *HelperEnv             `json:"env,omitempty"`
}
