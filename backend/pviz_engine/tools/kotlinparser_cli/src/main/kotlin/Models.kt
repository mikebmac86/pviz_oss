// SPDX-License-Identifier: AGPL-3.0-only
data class KotlinImport(
    val path: String,
    val alias: String? = null,
    val is_wildcard: Boolean = false
)

data class KotlinReferenceEvidence(
    val raw: String,
    val base_name: String? = null,
    val qualified_name: String? = null,
    val source_kind: String,

    // True only when the observed source form is a simple unqualified
    // symbol. Level 2 same-package and wildcard-package resolution must
    // reject qualified or member/nested references in the initial rollout.
    //
    // Examples:
    // - Deferred                         -> true
    // - kotlinx.coroutines.Deferred      -> false
    // - Outer.Inner                      -> false
    val is_unqualified: Boolean = true,

    // True only when the parser recognized this record in a code-level
    // syntactic position approved for conservative symbol resolution.
    //
    // Initial eligible source kinds are expected to include:
    // - supertype
    // - delegated_interface_type
    // - parameter_type
    // - return_type
    // - property_type
    // - generic_bound
    // - generic_argument
    // - annotation
    //
    // This must remain false for comments, KDoc, strings, arbitrary token
    // scans, and any unsupported or uncertain syntax position.
    val is_eligible_for_symbol_resolution: Boolean = false,

    // Optional source location for diagnostics, source verification, and
    // emitted-edge provenance. Coordinates are 1-based when populated.
    val line: Int? = null,
    val column: Int? = null,

    // "primary_type" for an outer type expression and "type_argument"
    // for a nested generic argument.
    val reference_role: String = "primary_type",

    // The containing generic expression for nested references.
    // Example: "List<InternalEvent>" for InternalEvent.
    val parent_reference: String? = null,

    // 0 for an outer type expression; 1+ for nested generic arguments.
    val type_argument_depth: Int = 0,

    // Distinguishes a real type reference from a declaration-scoped
    // generic parameter such as T, E, ResultT, or T1.
    //
    // Allowed values:
    // - "type_reference"
    // - "type_parameter"
    val symbol_role: String = "type_reference",

    // The generic declaration that introduced this type parameter.
    // Null for ordinary type references.
    //
    // Examples:
    // - "class Box<T>"
    // - "fun <E> map"
    // - "typealias Mapper<K, V>"
    val type_parameter_owner: String? = null,

    // Retained on the outer record as concise declaration metadata.
    val type_arguments: List<String> = emptyList()
)

data class KotlinCallReference(
    // Simple source-level callee name.
    //
    // Example:
    //     combine(a, b)
    // becomes:
    //     name = "combine"
    val name: String,

    // v1 only emits "unqualified_direct_call".
    //
    // Future values may include:
    // - "qualified_call"
    // - "member_call"
    // - "constructor_call"
    // - "extension_call"
    // - "invoke_call"
    val source_kind: String = "unqualified_direct_call",

    // Reserved for future qualified-call support.
    //
    // Example:
    //     kotlinx.coroutines.flow.combine(...)
    //
    // becomes:
    //     qualified_name = "kotlinx.coroutines.flow.combine"
    val qualified_name: String? = null,

    // True only when the callee is a simple unqualified name:
    //
    //     combine(...)
    //
    // False for:
    //
    //     flow.combine(...)
    //     this.combine(...)
    //     super.combine(...)
    //     receiver.combine(...)
    val is_unqualified_direct_call: Boolean = true,

    // Consumer-side ownership and lexical-shadowing guards.
    //
    // Any true value must suppress wildcard-package callable resolution.
    //
    // Example:
    //
    //     fun combine() {}
    //     fun use() = combine()
    //
    // The use-site call should have:
    //     shadowed_by_consumer_declaration = true
    val shadowed_by_local_function: Boolean = false,

    // Example:
    //
    //     fun use(combine: () -> Unit) = combine()
    val shadowed_by_parameter: Boolean = false,

    // Example:
    //
    //     val combine = { ... }
    //     combine()
    val shadowed_by_local_value: Boolean = false,

    // CR02-K3: declared type text of the innermost visible local value
    // that sets shadowed_by_local_value ("<lambda>" / "<callable_reference>"
    // / "<literal>" for an untyped local initialised that way; "<unknown>").
    val local_value_shadow_type: String? = null,

    // Example:
    //
    //     private val combine = { ... }
    //     fun use() = combine()
    val shadowed_by_property: Boolean = false,

    // Covers file-level or enclosing consumer declarations that should
    // take precedence over wildcard-imported package exports.
    //
    // Includes locally declared functions, classes, interfaces, objects,
    // type aliases, and other consumer-owned names that could plausibly
    // explain the call expression.
    val shadowed_by_consumer_declaration: Boolean = false,

    // PViz Pass 8 (PVIZ-038): caller-identified call evidence for the
    // canonical function-level call graph.
    //
    // Fully-qualified (package + enclosing-class-chain + display-name)
    // identity of the function/method lexically enclosing this call
    // expression, built with the same `fqNameOf` convention used for
    // KotlinFunction.fq_name so the Python resolver can match them
    // directly. Null when the call is not inside any named function
    // (e.g. a top-level property initializer or class-body initializer).
    //
    // PVIZ-084 / PVIZ-101 (PASS-50): when the enclosing function sits
    // inside another function or an object literal (a local function, a
    // member of an anonymous object), the chain also names every
    // enclosing function (`p.K.parse.lineOf`; `name(sig)` when that
    // function is overloaded in its container), property (`p.C.v`),
    // initializer (`<init>`) and object literal (`<anonymous#N>`, N =
    // 1-based document order among the object literals of the same
    // container), so such callers never collide with each other or with a
    // declared member. These callers have no KotlinFunction declaration.
    //
    // PVIZ-220 (PASS-82): synthetic initializer callers outside any named
    // function -- `p.<clinit>` (top-level property initializer/delegate),
    // `p.<get-x>` / `p.<set-x>` (top-level accessors), and for a LOCAL
    // classifier's property initializer / `init` block / secondary
    // constructor / accessor `<id>.<init>` / `<id>.<get-x>` / `<id>.<set-x>`
    // (id = KotlinLocalClassifier.id), never the enclosing function.
    val caller_function_fq: String? = null,

    // Fully-qualified name of the class/object/interface directly
    // enclosing `caller_function_fq`, if any. Null for top-level callers.
    // PVIZ-170 (PASS-67): when that nearest NAMED classifier is local, its
    // canonical KotlinLocalClassifier.id (`p.C.f.L`, the same chain as
    // `caller_function_fq` = `p.C.f.L.m`) instead of the legacy `p.C.L`.
    // Object literals are not named: their members keep the nearest named
    // enclosing classifier (the literal shows up as a barrier).
    val caller_class_fq: String? = null,

    // Receiver classification for a qualified call (`X.name(...)`):
    // "none" (unqualified call), "this", "super", "simple_name" (a bare
    // identifier receiver -- may be a local variable, a package/object
    // qualifier, or a class name), or "other" (any more complex receiver
    // expression, e.g. a chained call or array access -- never eligible
    // for resolution).
    val receiver_kind: String = "none",

    // The receiver's identifier text when receiver_kind == "simple_name".
    val receiver_name: String? = null,

    // 1-based source line of the call expression, retained as evidence
    // only (never part of symbol identity).
    val line: Int? = null,

    // PVIZ-044 (PASS-26): normalized parameter signature of the function
    // lexically enclosing this call -- the SAME `signatureOf` rendering
    // used for KotlinFunction.signature -- so the Python resolver can give
    // overloaded callers distinct identities. Null when there is no
    // enclosing named function.
    val caller_signature: String? = null,

    // PVIZ-043 (PASS-26): extension receiver type text of the enclosing
    // function when it is itself an extension function, so its caller
    // identity cannot collide with a same-named member of a class whose
    // simple name equals the receiver type text.
    val caller_receiver_type: String? = null,

    // PVIZ-043/PVIZ-044 (PASS-26): number of value arguments at the call
    // site (parenthesized arguments plus trailing lambdas). Null when any
    // argument uses the spread operator (arity then is not structurally
    // known).
    val argument_count: Int? = null,

    // PVIZ-043 (PASS-26): structurally proven static receiver type text
    // for a qualified call, with the syntactic proof that produced it in
    // `receiver_type_source`:
    //   string_literal / int_literal / ... -- literal receiver
    //   constructor_call         -- receiver is `Name(...)` (capitalized)
    //   local_declared_type      -- nearest visible local `val/var x: T`
    //   local_constructor_init   -- nearest visible local `val x = T(...)`
    //   local_literal_init       -- nearest visible local `val x = "..."`
    //   parameter_declared_type  -- enclosing function/lambda parameter `x: T`
    //   property_declared_type   -- enclosing class/file property `x: T`
    //   this_class               -- unlabeled `this` in a direct class member
    //   this_extension_receiver  -- unlabeled `this` in a top-level extension
    // Null whenever the receiver's type is not provable by these local
    // syntactic rules (smart-cast candidates included). The Python side
    // still has to resolve the text to an identity; this is evidence only.
    val receiver_type: String? = null,
    val receiver_type_source: String? = null,

    // PVIZ-081 (PASS-29): dotted qualifier text ("p.Widget",
    // "Widget.Companion", "Outer.Inner") when receiver_kind == "other" and
    // the receiver is a pure dot-qualified chain of simple names whose head
    // has no visible lexical value binding. Evidence only -- Python
    // resolves it to a type/object identity (or not at all).
    val receiver_qualifier: String? = null,

    // PVIZ-081/082 (PASS-29): true when the simple-name receiver (or the
    // head of a dotted chain) has a visible lexical binding -- local,
    // parameter, lambda parameter / implicit `it`, destructuring entry, or
    // a property of the directly enclosing class/file -- typed or not. Such
    // a receiver is a VALUE, never a class/object qualifier.
    val receiver_is_value_binding: Boolean = false,

    // PVIZ-082 (PASS-29): true when that nearest binding is a `var`
    // (reassignable): its declared/initializer type is then only the
    // static type, never proof of the runtime type at this call.
    val receiver_binding_mutable: Boolean = false,

    // PVIZ-097 (PASS-30): implicit-receiver proof for an UNQUALIFIED call
    // (receiver_kind == "none"): "this_class" exactly when the call sits in
    // a direct member function (no extension receiver) of a named,
    // non-local class/object with no lambda, object literal or nested
    // class/object between the call and that function -- i.e. the only
    // implicit receivers in play are that declaration's own `this` (and,
    // for inner classes, outer instances). Null otherwise (top-level or
    // local function, extension, lambda, anonymous object, initializer).
    // PVIZ-169 (PASS-67): "this_class_nested" when only lambdas, local
    // functions, object literals and local classes separate the call from
    // such a direct member function -- the class is then an implicit
    // receiver exactly when Python proves every `implicit_receiver_barriers`
    // entry transparent for the callee name.
    val implicit_receiver_source: String? = null,

    // PVIZ-096 (PASS-30): true when the receiver's type evidence head (or
    // the simple-name / dotted-chain qualifier head) names a LOCAL
    // class/object declared in an enclosing block. Local classifiers are
    // not part of the declaration facts, so Python must not resolve such a
    // name through file/package scope (the local declaration shadows it).
    val receiver_shadowed_by_local_classifier: Boolean = false,

    // PVIZ-101 (PASS-50): constructs between the call and the nearest
    // enclosing NAMED class/object (or the file) that may supply an
    // implicit receiver -- or rebind `this` -- ahead of that class,
    // innermost first:
    //   "anonymous_object"           an object literal (its own members and
    //                                supertypes are the innermost receiver)
    //   "extension_function:<Type>"  a named function with an extension
    //                                receiver (member or local extension)
    //   "lambda:<name>"              a lambda passed to an UNQUALIFIED call
    //                                `name(...) { }`
    //   "lambda:.<name>"             a lambda passed to a QUALIFIED call
    //                                `x.name { }`
    //   "lambda:"                    any other lambda (host not a simple
    //                                named call)
    // Empty when nothing may rebind the implicit receivers. Whether a host
    // lambda actually has a receiver is decided in Python (no types here).
    //
    // PVIZ-168/169/170 (PASS-67): an object literal is reported as
    // "anonymous_object:<id>" and the walk continues past LOCAL named
    // classes as "local_class:<id>" (it stops at the nearest NON-local
    // named class/object). <id> is the KotlinLocalClassifier.id of that
    // classifier. A classifier is reported only when the call sits in its
    // BODY (a call in its supertype list / constructor arguments is
    // evaluated outside its member scope).
    // PVIZ-239 (PASS-92): an enum entry with a body is reported as
    // "enum_entry:<fq>" (`p.E.A`, the caller_class_fq its body members
    // report) when the call sits in that body; the walk then stops at the
    // enum class.
    val implicit_receiver_barriers: List<String> = emptyList(),
    // PVIZ-211 (PASS-74): aligned with implicit_receiver_barriers -- the
    // line of a `lambda:` entry's host call, 0 for any other entry; empty
    // when no entry has a host call.
    val implicit_receiver_barrier_lines: List<Int> = emptyList(),
    // PVIZ-220 (PASS-82): aligned with implicit_receiver_barriers -- the
    // argument slot of a `lambda:` entry in its host call: "t" (trailing
    // lambda, binds the LAST value parameter), "<i>" (positional, 0-based,
    // only when no named or spread argument precedes it), "n:<name>"
    // (named argument); "" for any other entry / unknown. Empty when no
    // entry has a slot.
    val implicit_receiver_barrier_args: List<String> = emptyList(),
    // PVIZ-220 (PASS-82): `L().m()` -- the receiver is a call constructing
    // the lexically visible LOCAL class `L` (declared earlier in an
    // enclosing block): its KotlinLocalClassifier id. Null otherwise.
    // PVIZ-239 (PASS-92): also `x.m()` where `x` is the innermost visible
    // binding, a block-local `val x = L()` (no `var`, no delegate, a direct
    // unqualified constructor call of the LOCAL class L visible at the
    // declaration).
    val receiver_local_classifier: String? = null,
    // PVIZ-239 (PASS-92): a call in a primary-constructor parameter default
    // value (caller `<class>.<init>`) or in an enum entry's constructor
    // arguments (caller `<enum>.<clinit>`) of a NON-local named class: that
    // class's fq. No instance receiver exists there (caller_class_fq is
    // null); only the class's static scope (companion objects) precedes
    // top-level functions.
    val caller_static_scope_fq: String? = null
)

// PVIZ-168 / PVIZ-170 (PASS-67): an object literal or a LOCAL named
// class/object (declared inside a function, property initializer,
// initializer block or object literal). Local classifiers have no
// KotlinDeclaration record; this is the bounded member/supertype evidence
// the Python resolver needs to decide whether such a classifier is the
// implicit receiver that supplies an unqualified call.
//   id                     canonical identity: package + every enclosing
//                          segment, the same chain `caller_function_fq`
//                          uses (`p.C.f.L`, `p.C.f.<anonymous#1>`); local
//                          class members report it as `caller_class_fq`
//   kind                   "anonymous_object", "class", "interface",
//                          "object", "enum", ...
//   super_types            cleaned supertype texts, source order, distinct
//   shadowed_super_types   entries whose head names a local classifier of
//                          an enclosing block (never resolvable by Python)
//   delegated_super_types  entries implemented by delegation (`I by x`)
//   member_names           simple names of every member function (incl.
//                          member extensions), property and primary
//                          constructor val/var parameter, sorted
//   is_open                open/abstract/sealed class or interface
//   in_class_body          declared directly in a class body (a nested
//                          classifier: no outer implicit receiver unless
//                          is_inner)
//   context_class_fq       nearest enclosing NON-local named class/object
//                          (lexical type-resolution context), or null
data class KotlinLocalClassifier(
    val id: String,
    val kind: String,
    val name: String? = null,
    val line: Int? = null,
    val super_types: List<String> = emptyList(),
    val shadowed_super_types: List<String> = emptyList(),
    val delegated_super_types: List<String> = emptyList(),
    val member_names: List<String> = emptyList(),
    val is_open: Boolean = false,
    val is_inner: Boolean = false,
    val in_class_body: Boolean = false,
    val context_class_fq: String? = null,
    // PVIZ-212 (PASS-74): the classifier's own member functions (not member
    // extensions), as declaration records with fq_name "<id>.<name>" --
    // the same chain their callers report as caller_function_fq.
    val member_functions: List<KotlinFunction> = emptyList()
)

data class KotlinDeclaration(
    val name: String,
    val visibility: String = "public",
    val kind: String? = null,
    val fq_name: String? = null,
    val annotations: List<String> = emptyList(),
    val super_types: List<String> = emptyList(),

    // Provider-index eligibility metadata for conservative Level 2
    // type/annotation reference resolution.
    //
    // Only top-level, package-visible declarations are initial provider
    // candidates. Member and local declarations must be retained as false
    // positives guards, not provider candidates.
    val is_top_level: Boolean = true,
    val is_member: Boolean = false,
    val is_local: Boolean = false,

    // PVIZ-099 (PASS-50): `inner class` -- instances carry the outer
    // class's instance as an additional implicit receiver.
    val is_inner: Boolean = false
)

data class KotlinFunction(
    val name: String,
    val visibility: String = "public",
    val fq_name: String? = null,
    val receiver_type: String? = null,
    val return_type: String? = null,
    val parameter_types: List<String> = emptyList(),
    val is_top_level: Boolean = true,
    val is_member: Boolean = false,
    val is_extension: Boolean = false,
    val is_suspend: Boolean = false,
    val is_operator: Boolean = false,
    val is_infix: Boolean = false,
    val annotations: List<String> = emptyList(),

    // PVIZ-043/PVIZ-044 (PASS-26): declaration signature identity.
    //
    // `parameter_types` above is sorted+deduplicated (kept for existing
    // consumers) and therefore cannot distinguish f(Int, Int) from f(Int).
    // `signature` is the ordered, normalized rendering "(T1,T2,...)" from
    // signatureOf(): generic arguments dropped (JVM erasure -- overloads
    // differing only by type arguments cannot coexist), qualified names
    // joined with "_", function types rendered as FunctionN, vararg
    // marked with "*", nullability kept. Never contains '.', '#', '::' or
    // '->', so it is safe inside a PViz symbol id.
    val signature: String? = null,
    val simple_name: String? = null,
    val parameter_count: Int = 0,
    val required_parameter_count: Int = 0,
    val has_vararg: Boolean = false,
    // True when the extension receiver is one of the function's own type
    // parameters (fun <T> T.foo()) -- never matchable to a concrete type.
    val receiver_is_type_parameter: Boolean = false,
    // PVIZ-083 (PASS-40): the declaration carries the explicit `override`
    // modifier. Syntactic fact only: it proves the function overrides SOME
    // supertype member, never WHICH declaration (the parent may be
    // external/unresolved).
    val is_override: Boolean = false,
    // PVIZ-211 (PASS-74): one "<index>:<receiver>" entry per value
    // parameter whose declared type is syntactically a function type
    // (nullable / parenthesized / suspend unwrapped), in parameter order:
    // "1:" = no receiver (`() -> Unit`), "0:Base" = receiver type text
    // (`Base.() -> Unit`). Parameters of any other type (incl. a typealias
    // of a function type) are not listed.
    val function_type_parameters: List<String> = emptyList(),
    // PVIZ-220 (PASS-82): every value parameter's name, in parameter order
    // (maps a named lambda argument `b = { }` to its parameter index).
    val value_parameter_names: List<String> = emptyList(),
    // PVIZ-239 (PASS-92): every value parameter's written type text
    // (cleanTypeText, "" when absent), in parameter order -- the positional
    // view `parameter_types` (sorted, deduplicated) cannot give; Python
    // expands typealiases of function types through it.
    val value_parameter_types: List<String> = emptyList(),
    // PVIZ-239 (PASS-92): the type parameter names in scope of the
    // declaration -- its own and its enclosing classes' (a function-type
    // receiver `T` written with one of them is no type name); for local
    // classifier members only the function's own.
    val type_parameter_names: List<String> = emptyList()
)

data class KotlinTypeAlias(
    val name: String,
    val visibility: String = "public",
    val fq_name: String? = null,
    val target: String? = null,
    val annotations: List<String> = emptyList(),

    // Type aliases participate in the Kotlin type namespace. These flags
    // allow the later provider index to include only package-visible
    // top-level aliases and exclude member/local aliases in the initial
    // conservative resolver.
    val is_top_level: Boolean = true,
    val is_member: Boolean = false,
    val is_local: Boolean = false,
    // PVIZ-239 (PASS-92): the alias's own type parameter names
    // (`typealias H<T> = T.() -> Unit`: a receiver `T` is no type name).
    val type_parameter_names: List<String> = emptyList()
)

data class KotlinProperty(
    val name: String,
    val visibility: String = "public",
    val fq_name: String? = null,
    val type_ref: String? = null,
    val is_top_level: Boolean = true,
    val is_member: Boolean = false,
    val is_var: Boolean = false,
    val annotations: List<String> = emptyList()
)

data class KotlinProducerHint(
    // Fully-qualified (package + enclosing-class-chain + display-name)
    // identity of the producer function, same convention as
    // KotlinFunction.fq_name / KotlinCallReference.caller_function_fq.
    val function_fq: String,

    // Bare simple name of the constructed type, exactly as it appears at
    // the proven construction call site(s). Resolved to a concrete
    // (file, class) in Python (kotlin_call_graph.py), reusing the same
    // same-package/import identity index used for call resolution.
    val type_simple: String,

    // One of: direct_return, local_constructed_return, branch_agreement.
    val evidence_kind: String
)

// PVIZ-071 (PASS-21): one entry per `local.method(...)` call site whose
// receiver, at that point in the enclosing function body, is unambiguously
// bound (direct assignment, simple alias, or agreeing if/else branches --
// never a parameter/property/container) to the result of exactly one
// top-level call expression. `producer_receiver_kind`/`producer_receiver_name`
// describe how the PRODUCER call itself was invoked (none|this|simple_name,
// same encoding as KotlinCallReference's receiver_kind/receiver_name) so
// Python can resolve the producer's owner with the exact same same-package/
// import identity index used everywhere else -- never a second identity
// scheme. Resolution of `producer_method` to a canonical `producer_hints`
// entry (and from there to a produced type) happens entirely in
// kotlin_call_graph.py -- see KotlinExtractor.kt's collectReceiverBinds doc
// comment for the exact agree-or-drop rules.
data class KotlinReceiverBindRef(
    val caller_function_fq: String,
    val caller_class_fq: String? = null,
    val line: Int? = null,
    val receiver_name: String,
    val method: String,
    val producer_receiver_kind: String,
    val producer_receiver_name: String? = null,
    val producer_method: String
)

data class KotlinParsedFile(
    val ok: Boolean,
    val parse_status: String,
    val file_path: String,
    val package_name: String? = null,

    val imports: List<KotlinImport> = emptyList(),
    val imports_internal_specs: List<String> = emptyList(),
    val imports_external: List<String> = emptyList(),
    val imports_all_raw: List<String> = emptyList(),

    val classes: List<KotlinDeclaration> = emptyList(),
    val interfaces: List<KotlinDeclaration> = emptyList(),
    val objects: List<KotlinDeclaration> = emptyList(),
    val enums: List<KotlinDeclaration> = emptyList(),

    // Annotation declarations are distinct from annotation usages.
    //
    // Each record must use:
    //     kind = "annotation_class"
    //
    // and the KotlinDeclaration provider-eligibility flags above. Do not
    // use the `annotations` field below as a declaration index: that field
    // represents annotations applied to declarations/uses, not the files
    // that declare annotation classes.
    val annotation_classes: List<KotlinDeclaration> = emptyList(),

    val functions: List<KotlinFunction> = emptyList(),
    val type_aliases: List<KotlinTypeAlias> = emptyList(),
    val properties: List<KotlinProperty> = emptyList(),

    val annotations: List<String> = emptyList(),

    // Java-parser parity fields
    val declared_types: List<String> = emptyList(),
    val declared_types_fq: List<String> = emptyList(),
    val extends: List<String> = emptyList(),
    val implements: List<String> = emptyList(),
    val refs_type: List<KotlinReferenceEvidence> = emptyList(),
    val refs_supertype: List<KotlinReferenceEvidence> = emptyList(),
    val refs_annotation: List<KotlinReferenceEvidence> = emptyList(),
    val refs_qualified: List<KotlinReferenceEvidence> = emptyList(),

    // Narrow callable evidence for wildcard-gated package resolution.
    //
    // v1 is limited to syntactically unqualified direct calls. The
    // extractor may retain shadowed calls for diagnostics, but resolver
    // logic must reject any record with a true shadowing flag.
    val refs_call: List<KotlinCallReference> = emptyList(),

    // PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
    val producer_hints: List<KotlinProducerHint> = emptyList(),

    // PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
    val receiver_binds: List<KotlinReceiverBindRef> = emptyList(),

    // PVIZ-168 / PVIZ-170 (PASS-67): object literals and local classifiers.
    val local_classifiers: List<KotlinLocalClassifier> = emptyList(),

    val exports: List<String> = emptyList(),

    // FW-08/FW-09/FW-11 (campaign PVIZ-FRAMEWORK-20261020, pass F02):
    // registration-evidence call sites (see KotlinCallSite) and FW-10
    // per-declaration annotation facts (see KotlinAnnotationFact). Facts for
    // the framework adapters only; refs_call / annotations are unchanged.
    val call_sites: List<KotlinCallSite> = emptyList(),
    val annotation_facts: List<KotlinAnnotationFact> = emptyList(),
    // Phase 7 (2026-12-02): every `const val` of the file (top level, objects, companion objects) with its
    // initializer as an argument fact, for URLs built from constants.
    val string_consts: List<KotlinStringConst> = emptyList(),

    val problems: List<String> = emptyList(),
    val loc_code: Int? = null,
    val error: String? = null
)

// FW-08/FW-09 (pass F02): one bounded call argument. kind: string (value) |
// template (value, `{?}` per substitution, partial) | number | bool | char |
// null | name (identifier) | callable_ref (`::f` / `C::m` / `this::m`: name +
// receiver text) | lambda (ordinal among the lambdas of the enclosing named
// function, source order; params) | call (name, pos) | other (text).
// arg_name: a named argument's name.
data class KotlinArg(
    val index: Int,
    val kind: String,
    val value: String? = null,
    val partial: Boolean = false,
    val name: String? = null,
    val receiver: String? = null,
    val lambda: Int? = null,
    val params: List<String>? = null,
    val arg_name: String? = null,
    val pos: List<Int>? = null,
    // Phase 7 (2026-12-02): the pieces of a template with substitutions / the operands of a `+` (literal pieces
    // are kind string), so a constant declared elsewhere can be read; local = a name a local value or a
    // parameter shadows
    val parts: List<KotlinArg>? = null,
    val local: Boolean = false
)

// Phase 7 (2026-12-02): a `const val`. owner: the package (top level), the object's fq name, or the class fq
// name + ".Companion" for a companion object's member.
data class KotlinStringConst(
    val owner: String,
    val name: String,
    val init: KotlinArg
)

// FW-08/FW-11 (pass F02): a call with value or lambda arguments. pos =
// [line, start offset of the callee name] (unique in the file);
// lambda_host = pos of the call whose lambda argument lexically contains
// this call (innermost; DSL nesting such as Ktor `route("/x") { get(..) }`);
// receiver_pos = pos of a call receiver (`a.b().c()`); shadowed = an
// unqualified callee name is shadowed by a local / same-file declaration.
// Phase 7 (cross-talk clients): a qualified call is recorded without arguments too, so a builder chain
// (`web.get().uri("/x")`) is whole. For a simple-name receiver: receiver_decl = the kind of its nearest visible
// binding (null: no binding is visible, the name is a type, an object or declared elsewhere), receiver_decl_type
// = that binding's declared or constructor-initialized type as written, receiver_binding = pos of the call that
// initializes it when it is a `val` (`val web = WebClient.create("..")`).
data class KotlinCallSite(
    val name: String,
    val pos: List<Int>,
    val caller_function_fq: String? = null,
    val caller_class_fq: String? = null,
    val caller_signature: String? = null,
    val caller_receiver_type: String? = null,
    val qualified: Boolean = false,
    val receiver_kind: String = "none",
    val receiver_name: String? = null,
    val receiver_pos: List<Int>? = null,
    val shadowed: Boolean = false,
    val args: List<KotlinArg> = emptyList(),
    val lambda_host: List<Int>? = null,
    val receiver_decl: String? = null,
    val receiver_decl_type: String? = null,
    val receiver_binding: List<Int>? = null
)

// FW-10 (pass F02): annotations of one declaration. target_kind: type |
// function | constructor | property | parameter.
data class KotlinAnnotationFact(
    val target_kind: String,
    val owner_fq: String? = null,
    val name: String,
    val param_index: Int? = null,
    val line: Int? = null,
    val annotations: List<KotlinAnnotationUse> = emptyList()
)

// name as written; fq from a qualified spelling or an explicit (or aliased)
// import of that name (fq_source qualified|import), else null; members: a
// named argument by name, positional arguments as `value` / `value#<i>`.
data class KotlinAnnotationUse(
    val name: String,
    val fq: String? = null,
    val fq_source: String? = null,
    val members: Map<String, KotlinArg> = emptyMap()
)
