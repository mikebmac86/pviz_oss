// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Call-reference collection and the evidence comparators (moved out of KotlinExtractor).

internal val referenceEvidenceComparator = compareBy<KotlinReferenceEvidence>(
    { it.source_kind },
    { it.is_eligible_for_symbol_resolution },
    { it.is_unqualified },
    { it.line ?: Int.MAX_VALUE },
    { it.column ?: Int.MAX_VALUE },
    { it.reference_role },
    { it.symbol_role },
    { it.type_parameter_owner ?: "" },
    { it.type_argument_depth },
    { it.parent_reference ?: "" },
    { it.qualified_name ?: "" },
    { it.base_name ?: "" },
    { it.raw }
)

internal val callReferenceComparator = compareBy<KotlinCallReference>(
    { it.source_kind },
    { it.name },
    { it.qualified_name ?: "" },
    { it.is_unqualified_direct_call },
    { it.shadowed_by_local_function },
    { it.shadowed_by_parameter },
    { it.shadowed_by_local_value },
    { it.shadowed_by_property },
    { it.shadowed_by_consumer_declaration },
    { it.caller_function_fq ?: "" },
    { it.receiver_kind },
    { it.receiver_name ?: "" },
    { it.line ?: Int.MAX_VALUE }
)

internal fun collectCallReferences(
    psiFile: KtFile,
    packageName: String?,
    localClassifiersOut: MutableList<KotlinLocalClassifier>,
    callSitesOut: MutableList<KotlinCallSite> = mutableListOf(),
    stringConstsOut: MutableList<KotlinStringConst> = mutableListOf()
): List<KotlinCallReference> {
    val out = mutableSetOf<KotlinCallReference>()
    val fileText = psiFile.text

    fun lineOf(element: PsiElement?): Int? {
        val offset = element?.textRange?.startOffset ?: return null
        if (offset < 0 || offset > fileText.length) {
            return null
        }
        return fileText.substring(0, offset).count { it == '\n' } + 1
    }

    fun displayNameOfFunction(fn: KtNamedFunction): String? {
        val name = fn.name?.trim() ?: return null
        val receiverType = cleanTypeText(fn.receiverTypeReference?.text)
        return if (!receiverType.isNullOrBlank()) "$receiverType.$name" else name
    }

    fun nearestEnclosingFunction(element: PsiElement): KtNamedFunction? {
        var current: PsiElement? = element.parent
        while (current != null) {
            if (current is KtNamedFunction) {
                return current
            }
            current = current.parent
        }
        return null
    }

    fun ownerClassPartsOf(element: PsiElement): List<String> {
        val parts = mutableListOf<String>()
        var current = element.parent
        while (current != null) {
            if (current is KtClassOrObject) {
                val className = current.name
                if (!className.isNullOrBlank()) {
                    parts.add(className)
                }
            }
            current = current.parent
        }
        return parts.asReversed()
    }

    // Walks up from the enclosing function itself (not from the call
    // expression) so that a local class/object declared *inside* the
    // function body is never mistaken for one of its owners.
    // PVIZ-084 / PVIZ-101 (PASS-50): object literal -> 1-based document
    // order among the object literals of its container (see
    // objectLiteralContainerOf), memoized per file.
    val objectLiteralOrdinals = HashMap<KtObjectLiteralExpression, Int>()

    fun objectLiteralContainerOf(literal: KtObjectLiteralExpression): PsiElement {
        var current: PsiElement? = literal.parent
        while (current != null) {
            when (current) {
                is KtNamedFunction, is KtProperty, is KtClassInitializer,
                is KtSecondaryConstructor, is KtClassOrObject, is KtFile -> return current
            }
            current = current.parent
        }
        return literal.containingFile
    }

    fun objectLiteralOrdinalOf(literal: KtObjectLiteralExpression): Int {
        objectLiteralOrdinals[literal]?.let { return it }
        val container = objectLiteralContainerOf(literal)
        var n = 0
        container.accept(object : KtTreeVisitorVoid() {
            override fun visitObjectLiteralExpression(expression: KtObjectLiteralExpression) {
                if (objectLiteralContainerOf(expression) === container) {
                    n += 1
                    objectLiteralOrdinals[expression] = n
                }
                super.visitObjectLiteralExpression(expression)
            }
        })
        return objectLiteralOrdinals[literal] ?: 0
    }

    // An enclosing function's segment in a caller chain: its display
    // name, plus its signature when a same-named (same receiver)
    // function shares its container.
    fun enclosingFunctionSegmentOf(fn: KtNamedFunction): String {
        val display = displayNameOfFunction(fn) ?: return "<anonymous_fun>"
        val siblings: List<PsiElement> = when (val p = fn.parent) {
            is KtClassBody -> p.declarations
            is KtFile -> p.declarations
            is KtBlockExpression -> p.statements
            else -> emptyList()
        }
        val receiver = cleanTypeText(fn.receiverTypeReference?.text)
        val overloaded = siblings.any {
            it is KtNamedFunction && it !== fn && it.name == fn.name &&
                cleanTypeText(it.receiverTypeReference?.text) == receiver
        }
        return if (overloaded) display + signatureOf(fn) else display
    }

    // Segments (outermost first, package excluded) of `start` and
    // everything enclosing it, plus whether a function, property,
    // initializer or object literal is among them.
    fun chainFrom(start: PsiElement?): Pair<List<String>, Boolean> {
        val parts = mutableListOf<String>()
        var local = false
        var current: PsiElement? = start
        while (current != null && current !is KtFile) {
            when (current) {
                is KtObjectLiteralExpression -> {
                    local = true
                    parts.add("<anonymous#${objectLiteralOrdinalOf(current)}>")
                }
                is KtNamedFunction -> {
                    local = true
                    parts.add(enclosingFunctionSegmentOf(current))
                }
                is KtProperty -> {
                    local = true
                    current.name?.trim()?.takeIf { it.isNotBlank() }?.let { parts.add(it) }
                }
                is KtClassInitializer, is KtSecondaryConstructor -> {
                    local = true
                    parts.add("<init>")
                }
                is KtClassOrObject -> {
                    val className = current.name
                    if (!className.isNullOrBlank()) {
                        parts.add(className)
                    }
                }
            }
            current = current.parent
        }
        return parts.asReversed() to local
    }

    // Segments of everything enclosing `fn`, or null when only named
    // classes/objects enclose it -- then the legacy owner-class
    // identity applies unchanged.
    fun callerChainOf(fn: KtNamedFunction): List<String>? {
        val (parts, local) = chainFrom(fn.parent)
        return if (local) parts else null
    }

    // PVIZ-168 / PVIZ-170 (PASS-67): canonical identity of an object
    // literal or local classifier -- the chain its members'
    // caller_function_fq already use (`p.C.f.L`, `p.C.f.<anonymous#1>`).
    fun localClassifierIdOf(decl: KtClassOrObject): String? {
        val start: PsiElement = if (decl is KtObjectDeclaration && decl.isObjectLiteral()) {
            decl.parent as? KtObjectLiteralExpression ?: return null
        } else {
            decl
        }
        return fqNameOf(packageName, chainFrom(start).first)
    }

    // PVIZ-239 (PASS-92): the LOCAL class a block-local `val` is
    // initialized with -- `val x = L()` / `val x: T = L()`: a direct,
    // unqualified, type-argument-free constructor call of the local
    // class L visible at the declaration (visibleLocalClassOf). Null for
    // anything else (var, delegate, any other initializer).
    fun constructedLocalClassIdOf(property: KtProperty): String? {
        if (property.isVar || property.hasDelegate()) return null
        val init = property.initializer as? KtCallExpression ?: return null
        if (init.typeArguments.isNotEmpty()) return null
        val ctorName = (init.calleeExpression as? KtNameReferenceExpression)?.getReferencedName()?.trim()
            ?: return null
        return visibleLocalClassOf(init, ctorName)?.let { localClassifierIdOf(it) }
    }

    fun nearestNamedClassifierOf(element: PsiElement): KtClassOrObject? {
        var current = element.parent
        while (current != null) {
            if (current is KtClassOrObject && !current.name.isNullOrBlank()) return current
            current = current.parent
        }
        return null
    }

    // Declared (legacy) fq of a NON-local classifier.
    fun nonLocalFqOf(decl: KtClassOrObject): String? {
        val parts = mutableListOf<String>()
        var current: PsiElement? = decl
        while (current != null && current !is KtFile) {
            if (current is KtClassOrObject) {
                val name = current.name?.trim()
                when {
                    !name.isNullOrBlank() -> parts.add(name)
                    current is KtObjectDeclaration && current.isCompanion() -> parts.add("Companion")
                }
            }
            current = current.parent
        }
        return fqNameOf(packageName, parts.asReversed())
    }

    // PVIZ-211 (PASS-74): a call outside any named function but inside a
    // member property initializer / delegate, an accessor, an `init`
    // block or a secondary constructor of a NON-local classifier gets
    // that classifier's `<init>` / `<get-x>` / `<set-x>` caller
    // identity; anything else (top-level properties, local classifiers'
    // initializers) keeps no caller.
    fun initializerContextOf(expression: KtElement): Pair<String?, String?> {
        val container = memberInitializerContainerOf(expression) ?: return null to null
        val segment = when (container) {
            is KtPropertyAccessor -> {
                val prop = container.property.name?.trim()?.takeIf { it.isNotBlank() } ?: return null to null
                if (container.isGetter) "<get-$prop>" else "<set-$prop>"
            }
            else -> "<init>"
        }
        val ownerParts = ownerClassPartsOf(container)
        if (ownerParts.isEmpty()) return null to null
        return fqNameOf(packageName, ownerParts + segment) to fqNameOf(packageName, ownerParts)
    }

    // PVIZ-220 (PASS-82): a call in a property initializer / delegate,
    // accessor, `init` block or secondary constructor of a LOCAL
    // classifier (object literal or local named class) -- reached
    // without crossing a named function or another classifier -- gets
    // `<id>.<init>` / `<id>.<get-x>` / `<id>.<set-x>` (id =
    // KotlinLocalClassifier.id), with the caller_class_fq its member
    // functions report; never the enclosing function's identity.
    fun localInitializerContextOf(expression: KtElement): Pair<String?, String?>? {
        val container = memberInitializerContainerOf(expression) ?: return null
        val member: PsiElement = if (container is KtPropertyAccessor) container.property else container
        val owner = (member.parent as? KtClassBody)?.parent as? KtClassOrObject ?: return null
        if (!isLocalClassifierDecl(owner)) return null
        val id = localClassifierIdOf(owner) ?: return null
        val segment = when (container) {
            is KtPropertyAccessor -> {
                val prop = container.property.name?.trim()?.takeIf { it.isNotBlank() } ?: return null
                if (container.isGetter) "<get-$prop>" else "<set-$prop>"
            }
            else -> "<init>"
        }
        val classFq = if (!owner.name.isNullOrBlank()) id else {
            val named = nearestNamedClassifierOf(owner)
            when {
                named == null -> null
                isLocalClassifierDecl(named) -> localClassifierIdOf(named)
                else -> nonLocalFqOf(named)
            }
        }
        return "$id.$segment" to classFq
    }

    // PVIZ-220 (PASS-82): a call in a TOP-LEVEL property initializer /
    // delegate (`p.<clinit>`) or accessor (`p.<get-x>` / `p.<set-x>`),
    // outside any named function or classifier.
    fun topLevelInitializerContextOf(expression: KtElement): Pair<String?, String?> {
        var current: PsiElement? = expression.parent
        while (current != null && current !is KtFile) {
            when (current) {
                is KtNamedFunction, is KtClassOrObject, is KtObjectLiteralExpression -> return null to null
                is KtPropertyAccessor -> if (current.property.parent is KtFile) {
                    val prop = current.property.name?.trim()?.takeIf { it.isNotBlank() } ?: return null to null
                    return fqNameOf(packageName, listOf(if (current.isGetter) "<get-$prop>" else "<set-$prop>")) to null
                }
                is KtProperty -> if (current.parent is KtFile) {
                    return fqNameOf(packageName, listOf("<clinit>")) to null
                }
            }
            current = current.parent
        }
        return null to null
    }

    // PVIZ-239 (PASS-92): a call in a primary-constructor parameter's
    // default value (`<class>.<init>`) or in an enum entry's
    // constructor arguments (`<enum>.<clinit>`) of a NON-local named
    // class, reached without crossing a named function, accessor,
    // initializer, object literal or another classifier (lambdas are
    // crossed: they are reported as barriers). Returns (caller fq,
    // static-scope class fq) -- see Models.kt caller_static_scope_fq.
    fun staticInitializerContextOf(expression: KtElement): Pair<String, String>? {
        val offset = expression.textRange.startOffset
        var current: PsiElement? = expression.parent
        while (current != null && current !is KtFile) {
            when (current) {
                is KtNamedFunction, is KtPropertyAccessor, is KtClassInitializer,
                is KtSecondaryConstructor, is KtObjectLiteralExpression -> return null
                is KtProperty -> if (current.parent !is KtBlockExpression) return null
                is KtParameter -> {
                    val ctor = (current.parent as? KtParameterList)?.parent as? KtPrimaryConstructor
                    if (ctor != null) {
                        val default = current.defaultValue ?: return null
                        if (!default.textRange.contains(offset)) return null
                        val cls = ctor.getContainingClassOrObject()
                        if (cls.name.isNullOrBlank() || isLocalClassifierDecl(cls) || cls is KtEnumEntry) return null
                        val fq = nonLocalFqOf(cls) ?: return null
                        return "$fq.<init>" to fq
                    }
                }
                is KtEnumEntry -> {
                    val args = current.initializerList ?: return null
                    if (!args.textRange.contains(offset)) return null
                    val enumClass = (current.parent as? KtClassBody)?.parent as? KtClass ?: return null
                    if (enumClass.name.isNullOrBlank() || isLocalClassifierDecl(enumClass)) return null
                    val fq = nonLocalFqOf(enumClass) ?: return null
                    return "$fq.<clinit>" to fq
                }
                is KtClassOrObject -> return null
            }
            current = current.parent
        }
        return null
    }

    fun callerContextOf(expression: KtElement): Pair<String?, String?> {
        localInitializerContextOf(expression)?.let { return it }
        val fn = nearestEnclosingFunction(expression) ?: run {
            val member = initializerContextOf(expression)
            return if (member.first != null) member else topLevelInitializerContextOf(expression)
        }
        val displayName = displayNameOfFunction(fn) ?: return null to null
        val ownerParts = ownerClassPartsOf(fn)
        val chain = callerChainOf(fn)
        val functionFq = fqNameOf(packageName, (chain ?: ownerParts) + displayName)
        // PVIZ-170 (PASS-67): a member of a LOCAL class reports the
        // local class's canonical chain identity (`p.C.f.L`), never the
        // legacy `p.C.L` that collides across enclosing functions.
        val owner = if (ownerParts.isNotEmpty()) nearestNamedClassifierOf(fn) else null
        val classFq = when {
            ownerParts.isEmpty() -> null
            owner != null && isLocalClassifierDecl(owner) -> localClassifierIdOf(owner)
            else -> fqNameOf(packageName, ownerParts)
        }
        return functionFq to classFq
    }

    // PVIZ-101 (PASS-50) / PVIZ-168-170 (PASS-67): see Models.kt
    // `implicit_receiver_barriers`. Walks from the call to the nearest
    // enclosing NON-local named class/object (or the file), innermost
    // first; object literals and local classifiers are reported with
    // their canonical id only when the call sits in their body.
    // PVIZ-211 (PASS-74): each entry paired with the line of a lambda's
    // host call (0 for every other construct / no host call).
    // PVIZ-220 (PASS-82): and the lambda's argument slot (Models.kt
    // implicit_receiver_barrier_args; "" for every other construct).
    fun implicitReceiverBarrierEntriesOf(call: KtElement): List<Triple<String, Int, String>> {
        val out = mutableListOf<Triple<String, Int, String>>()
        var prev: PsiElement = call
        var current: PsiElement? = call.parent
        while (current != null && current !is KtFile) {
            when (current) {
                is KtLambdaExpression -> out.add(
                    Triple(
                        "lambda:" + lambdaHostOf(current),
                        lambdaHostCallOf(current)?.let { lineOf(it) } ?: 0,
                        lambdaArgumentSlotOf(current),
                    )
                )
                is KtNamedFunction -> {
                    val receiver = cleanTypeText(current.receiverTypeReference?.text)
                    if (!receiver.isNullOrBlank()) out.add(Triple("extension_function:$receiver", 0, ""))
                }
                is KtEnumEntry -> {
                    // PVIZ-239 (PASS-92): see Models.kt.
                    val enumClass = (current.parent as? KtClassBody)?.parent as? KtClassOrObject
                    if (current.body === prev && enumClass != null && !isLocalClassifierDecl(enumClass)) {
                        nonLocalFqOf(current)?.let { out.add(Triple("enum_entry:$it", 0, "")) }
                    }
                    return out
                }
                is KtClassOrObject -> {
                    if (!isLocalClassifierDecl(current)) return out
                    if (current.body === prev) {
                        val literal = current is KtObjectDeclaration && current.isObjectLiteral()
                        val tag = if (literal) "anonymous_object" else "local_class"
                        val id = localClassifierIdOf(current)
                        out.add(Triple(if (id != null) "$tag:$id" else tag, 0, ""))
                    }
                }
            }
            prev = current
            current = current.parent
        }
        return out
    }

    fun implicitReceiverBarriersOf(call: KtElement): List<String> =
        implicitReceiverBarrierEntriesOf(call).map { it.first }

    fun implicitReceiverBarrierLinesOf(call: KtElement): List<Int> {
        val lines = implicitReceiverBarrierEntriesOf(call).map { it.second }
        return if (lines.any { it != 0 }) lines else emptyList()
    }

    fun implicitReceiverBarrierArgsOf(call: KtElement): List<String> {
        val slots = implicitReceiverBarrierEntriesOf(call).map { it.third }
        return if (slots.any { it.isNotEmpty() }) slots else emptyList()
    }

    // PVIZ-097 (PASS-30) / PVIZ-169 (PASS-67): "this_class" as before;
    // otherwise "this_class_nested" when only lambdas, local functions,
    // object literals and local classifiers separate the call from a
    // direct member function of a named, non-local class/object (see
    // Models.kt `implicit_receiver_source`).
    fun implicitReceiverSourceOf(call: KtCallExpression): String? {
        implicitReceiverEvidence(call)?.let { return it }
        var crossed = false
        var current: PsiElement? = call.parent
        while (current != null && current !is KtFile) {
            // PVIZ-211 (PASS-74): a member initializer / accessor / init
            // block / secondary constructor of a direct named class.
            if (isMemberInitializerContainer(current)) {
                if (isDirectInitializerOfNamedClass(current)) {
                    return if (crossed) "this_class_nested" else "this_class"
                }
                // PVIZ-220 (PASS-82): a LOCAL classifier's initializer is
                // walked through like its member functions.
                if (!isLocalClassifierInitializer(current)) return null
                crossed = true
            }
            when (current) {
                is KtLambdaExpression -> crossed = true
                is KtClassOrObject -> {
                    if (!isLocalClassifierDecl(current)) return null
                    crossed = true
                }
                is KtNamedFunction -> {
                    val owner = (current.parent as? KtClassBody)?.parent as? KtClassOrObject
                    if (owner != null && !isLocalClassifierDecl(owner)) {
                        return if (crossed && isDirectMemberOfNamedClass(current)) "this_class_nested" else null
                    }
                    crossed = true
                }
            }
            current = current.parent
        }
        return null
    }

    // PVIZ-168 / PVIZ-170 (PASS-67): see Models.kt KotlinLocalClassifier.
    fun localClassifierOf(decl: KtClassOrObject): KotlinLocalClassifier? {
        if (decl is KtEnumEntry) return null
        val id = localClassifierIdOf(decl) ?: return null
        val literal = decl is KtObjectDeclaration && decl.isObjectLiteral()
        val kind = when {
            literal -> "anonymous_object"
            decl is KtObjectDeclaration -> "object"
            decl is KtClass && decl.isInterface() -> "interface"
            decl is KtClass && decl.isEnum() -> "enum"
            decl is KtClass && decl.isAnnotation() -> "annotation_class"
            else -> "class"
        }
        val supers = mutableListOf<String>()
        val shadowed = mutableListOf<String>()
        val delegated = mutableListOf<String>()
        for (entry in decl.superTypeListEntries) {
            val text = cleanTypeText(entry.typeReference?.text ?: entry.text) ?: continue
            if (text !in supers) supers.add(text)
            val head = text.substringBefore('<').substringBefore('.').trim()
            if (head.isNotEmpty() && hasLocalClassifierShadow(entry, head) && text !in shadowed) {
                shadowed.add(text)
            }
            if (entry is KtDelegatedSuperTypeEntry && text !in delegated) delegated.add(text)
        }
        val members = sortedSetOf<String>()
        for (member in decl.declarations) {
            val memberName = when (member) {
                is KtNamedFunction -> member.name
                is KtProperty -> member.name
                else -> null
            }?.trim()
            if (!memberName.isNullOrBlank()) members.add(memberName)
        }
        for (parameter in decl.primaryConstructor?.valueParameters ?: emptyList()) {
            val parameterName = parameter.name?.trim()
            if (parameter.hasValOrVar() && !parameterName.isNullOrBlank()) members.add(parameterName)
        }
        val isOpen = decl is KtClass && (
            decl.isInterface() || decl.hasModifier(KtTokens.OPEN_KEYWORD) ||
                decl.hasModifier(KtTokens.ABSTRACT_KEYWORD) || decl.hasModifier(KtTokens.SEALED_KEYWORD)
            )
        var contextClass: String? = null
        var up: PsiElement? = decl.parent
        while (up != null && up !is KtFile) {
            if (up is KtClassOrObject && !isLocalClassifierDecl(up)) {
                contextClass = nonLocalFqOf(up)
                break
            }
            up = up.parent
        }
        return KotlinLocalClassifier(
            id = id,
            kind = kind,
            name = if (literal) null else decl.name?.trim()?.takeIf { it.isNotBlank() },
            line = lineOf(decl),
            super_types = supers,
            shadowed_super_types = shadowed,
            delegated_super_types = delegated,
            member_names = members.toList(),
            is_open = isOpen,
            is_inner = decl.hasModifier(KtTokens.INNER_KEYWORD),
            in_class_body = decl.parent is KtClassBody,
            context_class_fq = contextClass,
            member_functions = decl.declarations.filterIsInstance<KtNamedFunction>()
                .filter { it.receiverTypeReference == null && !it.name.isNullOrBlank() }
                .map { localMemberFunctionOf(it, id) }
        )
    }

    psiFile.accept(object : KtTreeVisitorVoid() {
        override fun visitClassOrObject(classOrObject: KtClassOrObject) {
            if (isLocalClassifierDecl(classOrObject)) {
                localClassifierOf(classOrObject)?.let { localClassifiersOut.add(it) }
            }
            super.visitClassOrObject(classOrObject)
        }
    })

    // PASS-26: (caller_signature, caller_receiver_type) of the same
    // enclosing function callerContextOf() names.
    fun callerSignatureOf(expression: KtElement): Pair<String?, String?> {
        val fn = nearestEnclosingFunction(expression) ?: return null to null
        if (fn.name.isNullOrBlank()) return null to null
        return signatureOf(fn) to cleanTypeText(fn.receiverTypeReference?.text)
    }

    fun argumentCountOf(expression: KtCallExpression): Int? {
        val args = expression.valueArgumentList?.arguments ?: emptyList()
        if (args.any { it.getSpreadElement() != null }) return null
        return args.size + expression.lambdaArguments.size
    }

    // ---- FW-08/FW-09/FW-11 (pass F02): registration-evidence call sites ----
    fun posOf(element: PsiElement): List<Int> = listOf(lineOf(element) ?: 0, element.textRange.startOffset)

    val lambdaOrdinals = HashMap<KtLambdaExpression, Int>()
    fun lambdaOrdinalOf(lambda: KtLambdaExpression): Int? {
        lambdaOrdinals[lambda]?.let { return it }
        val fn = nearestEnclosingFunction(lambda) ?: return null
        var i = 0
        fn.accept(object : KtTreeVisitorVoid() {
            override fun visitLambdaExpression(l: KtLambdaExpression) {
                i += 1
                lambdaOrdinals[l] = i
                super.visitLambdaExpression(l)
            }
        })
        return lambdaOrdinals[lambda]
    }

    // FW-09: `const val NAME = "<literal>"` declared once at the top level
    // of this file (a same-file constant with a single binding).
    val topLevelConsts: Map<String, String?> by lazy {
        val m = HashMap<String, String?>()
        for (d in psiFile.declarations) {
            val prop = d as? KtProperty ?: continue
            val n = prop.name ?: continue
            val init = prop.initializer as? KtStringTemplateExpression
            val lit = if (prop.hasModifier(KtTokens.CONST_KEYWORD) && init != null &&
                init.entries.all { it is KtLiteralStringTemplateEntry }) init.entries.joinToString("") { it.text } else null
            m[n] = if (m.containsKey(n)) null else lit
        }
        m
    }
    fun topLevelConstString(name: String): String? = topLevelConsts[name]

    fun argOf(raw: KtExpression?, index: Int, argName: String?): KotlinArg {
        var e: KtExpression? = raw
        while (e is KtParenthesizedExpression) e = e.expression
        fun bounded(t: String): String = if (t.length <= 256) t else t.substring(0, 256)
        return when (e) {
            null -> KotlinArg(index, "other", arg_name = argName)
            is KtStringTemplateExpression -> {
                var partial = false
                var substitutions = false
                val sb = StringBuilder()
                val parts = mutableListOf<KotlinArg>()
                for (entry in e.entries) {
                    when (entry) {
                        is KtLiteralStringTemplateEntry -> {
                            sb.append(entry.text)
                            parts.add(KotlinArg(parts.size, "string", value = entry.text))
                        }
                        is KtEscapeStringTemplateEntry -> {
                            sb.append(entry.unescapedValue)
                            parts.add(KotlinArg(parts.size, "string", value = entry.unescapedValue))
                        }
                        else -> {
                            // Phase 7 (2026-12-02): `$BASE` / `${BASE}` of a same-file constant is its text
                            substitutions = true
                            val sub = entry.expression?.let { argOf(it, parts.size, null) } ?: KotlinArg(parts.size, "other")
                            if (sub.kind == "const_ref" && sub.value != null) sb.append(sub.value)
                            else { sb.append("{?}"); partial = true }
                            parts.add(sub)
                        }
                    }
                }
                KotlinArg(index, if (partial) "template" else "string", value = bounded(sb.toString()),
                    partial = partial, arg_name = argName,
                    parts = if (substitutions && parts.size <= 16) parts else null)
            }
            is KtBinaryExpression -> {
                if (e.operationToken != KtTokens.PLUS) KotlinArg(index, "other", value = bounded(e.text), arg_name = argName)
                else {
                    // Phase 7 (2026-12-02): `BASE + PATH`: the operands; folded when all are literals / constants
                    val ops = mutableListOf<KtExpression>()
                    fun flatten(x: KtExpression?) {
                        var y = x
                        while (y is KtParenthesizedExpression) y = y.expression
                        if (y is KtBinaryExpression && y.operationToken == KtTokens.PLUS) { flatten(y.left); flatten(y.right) }
                        else if (y != null) ops.add(y)
                    }
                    flatten(e)
                    val parts = ops.take(16).mapIndexed { i, x -> argOf(x, i, null) }
                    val known = ops.size <= 16 && parts.all { (it.kind == "string" || it.kind == "const_ref") && it.value != null }
                    if (known) KotlinArg(index, "string", value = bounded(parts.joinToString("") { it.value ?: "" }),
                        arg_name = argName)
                    else KotlinArg(index, "other", value = bounded(e.text), arg_name = argName,
                        // arithmetic (`1 + 2`) is no URL
                        parts = if (ops.size <= 16 && parts.none { it.kind == "number" }) parts else null)
                }
            }
            is KtConstantExpression -> {
                val t = e.text
                val k = when {
                    t == "true" || t == "false" -> "bool"
                    t == "null" -> "null"
                    t.startsWith("'") -> "char"
                    else -> "number"
                }
                KotlinArg(index, k, value = t, arg_name = argName)
            }
            is KtNameReferenceExpression -> {
                val ref = e.getReferencedName()
                // a member property of an enclosing class (or its companion) wins over the top-level constant;
                // it was not checked, so `get(PATH)` in a class with its own PATH took the top-level value
                val cv = topLevelConstString(ref)?.takeIf {
                    !hasLocalValueShadow(e, ref) && !hasParameterShadow(e, ref) && !hasMemberPropertyShadow(e, ref)
                }
                if (cv != null) KotlinArg(index, "const_ref", value = bounded(cv), name = ref, arg_name = argName)
                else KotlinArg(index, "name", name = ref, arg_name = argName,
                    local = hasLocalValueShadow(e, ref) || hasParameterShadow(e, ref))
            }
            is KtCallableReferenceExpression -> KotlinArg(index, "callable_ref",
                name = e.callableReference.getReferencedName(),
                receiver = e.receiverExpression?.text?.let { bounded(it) }, arg_name = argName)
            is KtLambdaExpression -> KotlinArg(index, "lambda", lambda = lambdaOrdinalOf(e),
                params = e.valueParameters.map { it.name ?: "_" }, arg_name = argName)
            is KtCallExpression -> KotlinArg(index, "call",
                name = (e.calleeExpression as? KtNameReferenceExpression)?.getReferencedName(),
                pos = e.calleeExpression?.let { posOf(it) }, arg_name = argName)
            is KtDotQualifiedExpression -> {
                val sel = e.selectorExpression
                if (sel is KtCallExpression) KotlinArg(index, "call",
                    name = (sel.calleeExpression as? KtNameReferenceExpression)?.getReferencedName(),
                    receiver = bounded(e.receiverExpression.text), pos = sel.calleeExpression?.let { posOf(it) },
                    arg_name = argName)
                else KotlinArg(index, "other", value = bounded(e.text), arg_name = argName)
            }
            else -> KotlinArg(index, "other", value = bounded(e.text), arg_name = argName)
        }
    }

    fun recordCallSite(expression: KtCallExpression, callee: KtNameReferenceExpression) {
        val valueArgs = expression.valueArgumentList?.arguments ?: emptyList()
        val lambdaArgs = expression.lambdaArguments
        val qualifiedCall = (expression.parent as? KtQualifiedExpression)?.selectorExpression == expression
        if (valueArgs.isEmpty() && lambdaArgs.isEmpty() && !qualifiedCall) return
        val args = mutableListOf<KotlinArg>()
        var i = 0
        for (va in valueArgs) {
            if (i >= 6) break
            val argName = va.getArgumentName()?.asName?.asString()
            // `f(*paths)` passes the array's elements, not one value: it was recorded as the plain name `paths`
            args.add(if (va.getSpreadElement() != null)
                KotlinArg(i, "spread", name = va.getArgumentExpression()?.text?.take(256), arg_name = argName)
            else argOf(va.getArgumentExpression(), i, argName))
            i += 1
        }
        for (la in lambdaArgs) {
            if (i >= 6) break
            args.add(argOf(la.getLambdaExpression(), i, null))
            i += 1
        }
        val qualified = (expression.parent as? KtQualifiedExpression)?.takeIf { it.selectorExpression == expression }
        val name = callee.getReferencedName().trim()
        var receiverKind = "none"
        var receiverName: String? = null
        var receiverPos: List<Int>? = null
        var receiverDecl: String? = null
        var receiverDeclType: String? = null
        var receiverBinding: List<Int>? = null
        if (qualified != null) {
            var r: KtExpression? = qualified.receiverExpression
            while (r is KtParenthesizedExpression) r = r.expression
            when (r) {
                // `this@Outer`: the label is the receiver name (null for a plain `this`)
                is KtThisExpression -> { receiverKind = "this"; receiverName = r.getLabelName() }
                // `super.m(x)` / `super@Outer.m(x)`: was "other"
                is KtSuperExpression -> { receiverKind = "super"; receiverName = r.getLabelName() }
                is KtNameReferenceExpression -> {
                    receiverKind = "simple_name"; receiverName = r.getReferencedName()
                    val binding = lexicalBindingOf(expression, r.getReferencedName().trim())
                    if (binding != null) {
                        receiverDecl = binding.evidence?.second ?: "untyped"
                        receiverDeclType = binding.evidence?.first
                        var init: KtExpression? = binding.valInitializer
                        while (init is KtParenthesizedExpression) init = init.expression
                        val initCall = when (init) {
                            is KtCallExpression -> init
                            is KtDotQualifiedExpression -> init.selectorExpression as? KtCallExpression
                            else -> null
                        }
                        receiverBinding = (initCall?.calleeExpression as? KtNameReferenceExpression)?.let { posOf(it) }
                    }
                }
                is KtCallExpression -> { receiverKind = "call"; receiverPos = r.calleeExpression?.let { posOf(it) } }
                // `a.b().c()` and the safe-call `a?.b()?.c()` (a KtSafeQualifiedExpression was "other", so the
                // chain lost its receiver_pos)
                is KtQualifiedExpression -> {
                    val sel = r.selectorExpression
                    val thisRecv = r.receiverExpression as? KtThisExpression
                    if (r is KtDotQualifiedExpression && thisRecv != null && thisRecv.getLabelName() == null
                            && sel is KtNameReferenceExpression) {
                        // Phase 7 (2026-12-02): `this.client.get(..)` is the member `client` (a property or a
                        // constructor `val`), as the plain name would be
                        val member = sel.getReferencedName()
                        receiverKind = "simple_name"; receiverName = member
                        val binding = lexicalBindingOf(expression, member.trim())
                        val src = binding?.evidence?.second
                        if (binding != null && src != null && (src.startsWith("property_") || src.startsWith("parameter_"))) {
                            receiverDecl = src
                            receiverDeclType = binding.evidence?.first
                        }
                    } else if (sel is KtCallExpression) { receiverKind = "call"; receiverPos = sel.calleeExpression?.let { posOf(it) } }
                    else receiverKind = "other"
                }
                else -> receiverKind = "other"
            }
        }
        // innermost lambda argument host
        var host: List<Int>? = null
        var p: PsiElement? = expression.parent
        while (p != null && p !is KtFile) {
            if (p is KtLambdaExpression) {
                host = lambdaHostCallOf(p)?.calleeExpression?.let { posOf(it) }
                break
            }
            if (p is KtNamedFunction || p is KtClassOrObject) break
            p = p.parent
        }
        val (fnFq, classFq) = callerContextOf(expression)
        val (sig, recv) = callerSignatureOf(expression)
        val shadowed = qualified == null && (hasLocalFunctionShadow(expression, name) ||
            hasConsumerDeclarationShadow(expression, name) || hasParameterShadow(expression, name) ||
            hasLocalValueShadow(expression, name))
        callSitesOut.add(KotlinCallSite(
            name = name, pos = posOf(callee), caller_function_fq = fnFq, caller_class_fq = classFq,
            caller_signature = sig, caller_receiver_type = recv, qualified = qualified != null,
            receiver_kind = receiverKind, receiver_name = receiverName, receiver_pos = receiverPos,
            shadowed = shadowed, args = args, lambda_host = host,
            receiver_decl = receiverDecl, receiver_decl_type = receiverDeclType, receiver_binding = receiverBinding
        ))
    }

    // Phase 7 (2026-12-02): the file's `const val`s, with their owner (package, object, class + ".Companion")
    fun collectConsts(decls: List<KtDeclaration>, owner: String) {
        for (d in decls) {
            when (d) {
                is KtProperty -> if (d.hasModifier(KtTokens.CONST_KEYWORD) && d.initializer != null && d.name != null) {
                    try {
                        stringConstsOut.add(KotlinStringConst(owner, d.name!!, argOf(d.initializer, 0, null)))
                    } catch (_: Exception) {
                    }
                }
                is KtObjectDeclaration -> {
                    val n = if (d.isCompanion()) "Companion" else d.name
                    if (n != null && !d.isObjectLiteral()) {
                        collectConsts(d.declarations, if (owner.isEmpty()) n else "$owner.$n")
                    }
                }
                is KtClassOrObject -> {
                    val n = d.name
                    if (n != null) collectConsts(d.declarations, if (owner.isEmpty()) n else "$owner.$n")
                }
                else -> {}
            }
        }
    }
    try {
        collectConsts(psiFile.declarations, packageName ?: "")
    } catch (_: Exception) {
    }

    psiFile.accept(object : KtTreeVisitorVoid() {
        override fun visitCallExpression(expression: KtCallExpression) {
            val callee = expression.calleeExpression
                as? KtNameReferenceExpression
            if (callee != null) {
                try {
                    recordCallSite(expression, callee)
                } catch (_: Exception) {
                }
            }

            if (callee != null) {
                val name = callee.getReferencedName().trim()

                if (isEligibleUnqualifiedCallableName(name)) {
                    val qualified = expression.parent as? KtQualifiedExpression
                    val isQualified = qualified != null &&
                        qualified.selectorExpression == expression

                    val (contextFn, callerClass) = callerContextOf(expression)
                    // PVIZ-239 (PASS-92): constructor-default / enum-entry-argument callers.
                    val staticCtx = if (contextFn == null) staticInitializerContextOf(expression) else null
                    val callerFn = contextFn ?: staticCtx?.first
                    val (callerSig, callerRecv) = callerSignatureOf(expression)
                    val argCount = argumentCountOf(expression)
                    val line = lineOf(expression)

                    if (!isQualified) {
                        // PViz Pass 6: Kotlin has no `new` keyword, so a
                        // constructor call (`Foo()`) is syntactically a call
                        // expression identical to a function call. Tag
                        // capitalized callee names distinctly so downstream
                        // consumers can treat them as construction/
                        // instantiation evidence rather than ordinary calls,
                        // without conflating the two in resolution.
                        val sourceKind = if (name.firstOrNull()?.isUpperCase() == true) {
                            "constructor_like_call"
                        } else {
                            "unqualified_direct_call"
                        }
                        out.add(
                            KotlinCallReference(
                                name = name,
                                source_kind = sourceKind,
                                is_unqualified_direct_call = true,
                                shadowed_by_local_function = hasLocalFunctionShadow(
                                    expression,
                                    name
                                ),
                                shadowed_by_parameter = hasParameterShadow(
                                    expression,
                                    name
                                ),
                                shadowed_by_local_value = hasLocalValueShadow(
                                    expression,
                                    name
                                ),
                                local_value_shadow_type = localValueShadowType(
                                    expression,
                                    name
                                ),
                                shadowed_by_property = hasPropertyShadow(
                                    expression,
                                    name
                                ),
                                shadowed_by_consumer_declaration =
                                    hasConsumerDeclarationShadow(
                                        expression,
                                        name
                                    ),
                                caller_function_fq = callerFn,
                                caller_class_fq = callerClass,
                                receiver_kind = "none",
                                line = line,
                                caller_signature = callerSig,
                                caller_receiver_type = callerRecv,
                                argument_count = argCount,
                                implicit_receiver_source = implicitReceiverSourceOf(expression),
                                implicit_receiver_barriers = implicitReceiverBarriersOf(expression),
                                implicit_receiver_barrier_lines = implicitReceiverBarrierLinesOf(expression),
                                implicit_receiver_barrier_args = implicitReceiverBarrierArgsOf(expression),
                                caller_static_scope_fq = staticCtx?.second
                            )
                        )
                    } else {
                        val receiverExpr = qualified!!.receiverExpression
                        var receiverKind = "other"
                        var receiverName: String? = null
                        // PVIZ-081/082 (PASS-29): see Models.kt.
                        var receiverQualifier: String? = null
                        var receiverIsValueBinding = false
                        var receiverBindingMutable = false
                        // PVIZ-239 (PASS-92): `val x = L(); x.m()`.
                        var receiverBoundLocalClass: String? = null

                        when (receiverExpr) {
                            // `this@Outer.m()`: the label is the receiver name (null for a plain `this`)
                            is KtThisExpression -> { receiverKind = "this"; receiverName = receiverExpr.getLabelName() }
                            is KtSuperExpression -> receiverKind = "super"
                            is KtNameReferenceExpression -> {
                                receiverKind = "simple_name"
                                receiverName = receiverExpr.getReferencedName().trim()
                                val binding = lexicalBindingOf(expression, receiverName)
                                receiverIsValueBinding = binding != null
                                receiverBindingMutable = binding?.mutable == true
                                receiverBoundLocalClass = binding?.blockLocalVal?.let { constructedLocalClassIdOf(it) }
                            }
                            is KtDotQualifiedExpression -> {
                                val chain = dottedNameChainOf(receiverExpr)
                                if (chain != null) {
                                    if (lexicalBindingOf(expression, chain.first()) == null) {
                                        receiverQualifier = chain.joinToString(".")
                                    } else {
                                        receiverIsValueBinding = true
                                    }
                                }
                            }
                            else -> receiverKind = "other"
                        }

                        // PVIZ-096 (PASS-30): a LOCAL class/object named like the
                        // receiver type / qualifier head shadows every file- or
                        // package-level declaration Python could resolve it to.
                        val rawEvidence = receiverTypeEvidence(receiverExpr, expression)
                        val qualifierHead = receiverQualifier?.substringBefore('.')
                            ?: (if (receiverKind == "simple_name" && !receiverIsValueBinding) receiverName else null)
                        val evidenceHead = rawEvidence?.first?.takeIf { it.isNotBlank() }
                            ?.substringBefore('<')?.substringBefore('.')?.trim()
                        val shadowedByLocalClassifier =
                            (qualifierHead != null && hasLocalClassifierShadow(expression, qualifierHead)) ||
                                (evidenceHead != null && hasLocalClassifierShadow(expression, evidenceHead))
                        val receiverEvidence = if (
                            evidenceHead != null && hasLocalClassifierShadow(expression, evidenceHead)
                        ) null else rawEvidence

                        out.add(
                            KotlinCallReference(
                                name = name,
                                source_kind = "qualified_call",
                                is_unqualified_direct_call = false,
                                caller_function_fq = callerFn,
                                caller_class_fq = callerClass,
                                receiver_kind = receiverKind,
                                receiver_name = receiverName,
                                line = line,
                                caller_signature = callerSig,
                                caller_receiver_type = callerRecv,
                                argument_count = argCount,
                                receiver_type = receiverEvidence?.first,
                                receiver_type_source = receiverEvidence?.second,
                                receiver_qualifier = receiverQualifier,
                                receiver_is_value_binding = receiverIsValueBinding,
                                receiver_binding_mutable = receiverBindingMutable,
                                receiver_shadowed_by_local_classifier = shadowedByLocalClassifier,
                                implicit_receiver_barriers = implicitReceiverBarriersOf(expression),
                                implicit_receiver_barrier_lines = implicitReceiverBarrierLinesOf(expression),
                                implicit_receiver_barrier_args = implicitReceiverBarrierArgsOf(expression),
                                receiver_local_classifier = receiverBoundLocalClass
                                    ?: (receiverExpr as? KtCallExpression)?.let { ctor ->
                                        val ctorName = (ctor.calleeExpression as? KtNameReferenceExpression)
                                            ?.getReferencedName()?.trim()
                                        ctorName?.let { visibleLocalClassOf(expression, it) }?.let { localClassifierIdOf(it) }
                                    },
                                caller_static_scope_fq = staticCtx?.second
                            )
                        )
                    }
                }
            }

            super.visitCallExpression(expression)
        }
    })

    return out.sortedWith(callReferenceComparator)
}

// ------------------------------------------------------------------
// PASS-26 (PVIZ-043 / PVIZ-044): signature identity + receiver evidence
// ------------------------------------------------------------------
