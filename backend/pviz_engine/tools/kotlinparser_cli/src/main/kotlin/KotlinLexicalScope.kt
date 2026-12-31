// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Lexical-scope lookups: bindings, shadows and smart-cast risk for a call's name.

/** Unlabeled `this`: only when no lambda/anonymous object sits between
 * the call and its enclosing named function (either could rebind
 * `this`), and that function is either a direct member of a named
 * class/object (-> the class) or a top-level extension (-> its
 * receiver type). Local functions are never trusted. */
internal fun thisReceiverEvidence(call: KtCallExpression): Pair<String, String>? {
    var current: PsiElement? = call.parent
    var fn: KtNamedFunction? = null
    while (current != null) {
        when (current) {
            is KtLambdaExpression, is KtObjectLiteralExpression, is KtClassOrObject -> return null
            is KtNamedFunction -> {
                fn = current
                break
            }
        }
        current = current.parent
    }
    val function = fn ?: return null
    val parent = function.parent
    val receiverType = cleanTypeText(function.receiverTypeReference?.text)
    if (parent is KtFile) {
        return if (receiverType != null) receiverType to "this_extension_receiver" else null
    }
    if (parent is KtClassBody && receiverType == null) {
        val owner = parent.parent as? KtClassOrObject ?: return null
        if (owner.name.isNullOrBlank()) return null
        // PVIZ-170 (PASS-67): a local class has no declaration record;
        // Python decides `this` through its local-classifier evidence.
        if (isLocalClassifierDecl(owner)) return null
        return "" to "this_class"
    }
    return null
}

internal fun declaredOrInitializerType(
    property: KtProperty,
    declaredSource: String,
    constructorSource: String,
    literalSource: String
): Pair<String, String>? {
    cleanTypeText(property.typeReference?.text)?.let { return it to declaredSource }
    if (property.hasDelegate()) return null
    val init = property.initializer ?: return null
    literalTypeOf(init)?.let { return it.first to literalSource }
    val callInit = init as? KtCallExpression ?: return null
    val callee = callInit.calleeExpression as? KtNameReferenceExpression ?: return null
    val name = callee.getReferencedName().trim()
    if (name.firstOrNull()?.isUpperCase() != true) return null
    return name to constructorSource
}

/** PVIZ-081 (PASS-29): `a.b.C` as ["a", "b", "C"] when the receiver is
 * a pure dot-qualified chain of simple names (no calls, safe-calls,
 * `this`, indexing); null otherwise. */
internal fun dottedNameChainOf(expr: KtExpression): List<String>? {
    return when (expr) {
        is KtNameReferenceExpression -> expr.getReferencedName().trim().takeIf { it.isNotBlank() }?.let { listOf(it) }
        is KtDotQualifiedExpression -> {
            val selector = expr.selectorExpression as? KtNameReferenceExpression ?: return null
            val head = dottedNameChainOf(expr.receiverExpression) ?: return null
            val last = selector.getReferencedName().trim().takeIf { it.isNotBlank() } ?: return null
            head + last
        }
        else -> null
    }
}

/** PVIZ-082 (PASS-29): the nearest visible lexical binding of a name.
 * `evidence` is its statically declared (or constructor/literal-
 * initialized) type, null when the binding exists but is untyped /
 * unknown. `mutable` is true for a `var` (local, property, or primary-
 * constructor `var` parameter): its initializer proves only the static
 * type, never the runtime type at a later use. */
internal data class LexicalBinding(
    val evidence: Pair<String, String>?,
    val mutable: Boolean,
    // PVIZ-239 (PASS-92): the binding is a `val` statement of an
    // enclosing block (the only binding `val x = L()` inference uses).
    val blockLocalVal: KtProperty? = null,
    // Phase 7: the initializer of a `val` property (local, member or top level), for the callers that follow
    // a client instance back to the call that built it.
    val valInitializer: KtExpression? = null
)

/** Nearest visible binding of `name` from `call` outward. Returns its
 * statically declared (or constructor/literal-initialized) type, or
 * null as soon as the nearest binding is untyped/unknown. Stops at the
 * first enclosing class or file boundary (inherited/outer members are
 * never guessed). */
internal fun lexicalTypeOfName(call: KtCallExpression, name: String): Pair<String, String>? =
    lexicalBindingOf(call, name)?.evidence

/** Same nearest-binding walk as lexicalTypeOfName, but distinguishes
 * "no visible binding" (null) from "a binding exists whose type is not
 * provable" (LexicalBinding with null evidence). */
internal fun lexicalBindingOf(call: KtCallExpression, name: String): LexicalBinding? {
    val callOffset = call.textRange.startOffset
    var current: PsiElement? = call.parent

    fun typed(type: String?, source: String, mutable: Boolean = false): LexicalBinding =
        LexicalBinding(type?.let { it to source }, mutable)

    fun ofProperty(property: KtProperty, declared: String, constructor: String, literal: String): LexicalBinding =
        LexicalBinding(declaredOrInitializerType(property, declared, constructor, literal), property.isVar,
            valInitializer = property.initializer?.takeIf { !property.isVar && !property.hasDelegate() })

    while (current != null) {
        when (current) {
            is KtBlockExpression -> {
                // a declaration is visible only after it ends: inside its own initializer the name is still
                // the outer one (`val web = web.get()` bound the call to its own val)
                val visible = current.statements.filter { it.textRange.endOffset <= callOffset }
                for (statement in visible.asReversed()) {
                    when (statement) {
                        is KtProperty -> if (statement.name?.trim() == name) {
                            return ofProperty(
                                statement,
                                "local_declared_type",
                                "local_constructor_init",
                                "local_literal_init"
                            ).copy(blockLocalVal = statement.takeIf { !it.isVar })
                        }
                        is KtDestructuringDeclaration -> if (statement.entries.any { it.name?.trim() == name }) {
                            return LexicalBinding(null, statement.isVar)
                        }
                        is KtNamedFunction, is KtClassOrObject -> Unit
                    }
                }
            }

            is KtFunctionLiteral -> {
                val params = current.valueParameters
                if (params.isEmpty() && name == "it") return LexicalBinding(null, false)
                params.firstOrNull { it.name?.trim() == name }?.let { param ->
                    return typed(cleanTypeText(param.typeReference?.text), "parameter_declared_type")
                }
                if (params.any { p -> p.destructuringDeclaration?.entries?.any { it.name?.trim() == name } == true }) {
                    return LexicalBinding(null, false)
                }
            }

            is KtNamedFunction -> {
                current.valueParameters.firstOrNull { it.name?.trim() == name }?.let { param ->
                    return typed(cleanTypeText(param.typeReference?.text), "parameter_declared_type")
                }
            }

            is KtForExpression -> {
                val loop = current.loopParameter
                if (loop != null) {
                    if (loop.name?.trim() == name) {
                        return typed(cleanTypeText(loop.typeReference?.text), "local_declared_type")
                    }
                    if (loop.destructuringDeclaration?.entries?.any { it.name?.trim() == name } == true) {
                        return LexicalBinding(null, false)
                    }
                }
            }

            is KtCatchClause -> {
                val param = current.catchParameter
                if (param?.name?.trim() == name) {
                    return typed(cleanTypeText(param.typeReference?.text), "parameter_declared_type")
                }
            }

            is KtWhenExpression -> {
                if (current.subjectVariable?.name?.trim() == name) return LexicalBinding(null, false)
            }

            is KtClassOrObject -> {
                current.declarations.filterIsInstance<KtProperty>()
                    .firstOrNull { it.name?.trim() == name }
                    ?.let { prop ->
                        return ofProperty(
                            prop,
                            "property_declared_type",
                            "property_constructor_init",
                            "property_literal_init"
                        )
                    }
                (current as? KtClass)?.primaryConstructorParameters
                    ?.firstOrNull { it.hasValOrVar() && it.name?.trim() == name }
                    ?.let { param ->
                        return typed(cleanTypeText(param.typeReference?.text), "property_declared_type", param.isMutable)
                    }
                // A name the class does not declare may be a member it inherits, which the parser cannot see:
                // stop. A class or object without supertypes inherits no property, so the lookup goes on to the
                // enclosing scopes (an outer class, the file's top-level vals); a top-level val used inside a
                // class used to have no binding at all, like a type name.
                if (current.superTypeListEntries.isNotEmpty()) return null
            }

            is KtFile -> {
                current.declarations.filterIsInstance<KtProperty>()
                    .firstOrNull { it.name?.trim() == name }
                    ?.let { prop ->
                        return ofProperty(
                            prop,
                            "property_declared_type",
                            "property_constructor_init",
                            "property_literal_init"
                        )
                    }
                return null
            }
        }
        current = current.parent
    }
    return null
}

/** Any `is`/`!is` check, `as`/`as?` cast or `when (name) { is ... }`
 * on `name` (or `this.name`) anywhere in the outermost enclosing
 * named function -- a smart cast could narrow the static type, so the
 * declared type is not trusted. */
internal fun hasSmartCastRisk(call: KtCallExpression, name: String): Boolean {
    var scope: PsiElement? = null
    var current: PsiElement? = call.parent
    while (current != null) {
        if (current is KtNamedFunction) scope = current
        if (current is KtClassOrObject || current is KtFile) break
        current = current.parent
    }
    val root = scope ?: return false
    val targets = setOf(name, "this.$name")
    var risk = false
    root.accept(object : KtTreeVisitorVoid() {
        override fun visitIsExpression(expression: KtIsExpression) {
            if (expression.leftHandSide.text.trim() in targets) risk = true
            super.visitIsExpression(expression)
        }

        override fun visitBinaryWithTypeRHSExpression(expression: KtBinaryExpressionWithTypeRHS) {
            if (expression.left.text.trim() in targets) risk = true
            super.visitBinaryWithTypeRHSExpression(expression)
        }

        override fun visitWhenExpression(expression: KtWhenExpression) {
            val subject = expression.subjectExpression?.text?.trim()
            if (subject != null && subject in targets &&
                expression.entries.any { entry -> entry.conditions.any { it is KtWhenConditionIsPattern } }
            ) {
                risk = true
            }
            super.visitWhenExpression(expression)
        }
    })
    return risk
}

internal fun isEligibleUnqualifiedCallableName(
    name: String
): Boolean {
    if (name.isBlank() || name in setOf("this", "super")) {
        return false
    }

    // Capitalized names (constructor-like calls) are now tagged with a
    // distinct source_kind ("constructor_like_call") above rather than
    // excluded, so consumers can resolve construction/instantiation
    // evidence conservatively (only against confirmed type providers)
    // without conflating it with ordinary function calls.
    return Regex("""[A-Za-z_][A-Za-z0-9_]*""").matches(name)
}

internal fun hasParameterShadow(
    element: KtElement,
    name: String
): Boolean {
    var current: PsiElement? = element.parent

    while (current != null) {
        when (current) {
            is KtNamedFunction -> {
                if (current.valueParameters.any {
                        it.name?.trim() == name
                    }
                ) {
                    return true
                }
            }

            is KtLambdaExpression -> {
                if (current.valueParameters.any {
                        it.name?.trim() == name
                    }
                ) {
                    return true
                }
            }

            is KtForExpression -> {
                if (current.loopParameter?.name?.trim() == name) {
                    return true
                }
            }

            is KtCatchClause -> {
                if (current.catchParameter?.name?.trim() == name) {
                    return true
                }
            }
        }

        current = current.parent
    }

    return false
}

// A property `name` of an enclosing class or object (a body property, a
// primary-constructor `val` / `var`, or a property of its companion object)
// is found before a top-level declaration of the same name: Kotlin resolves
// members first. Members inherited from a supertype are not visible here.
internal fun hasMemberPropertyShadow(
    element: KtElement,
    name: String
): Boolean {
    fun declares(owner: KtClassOrObject): Boolean =
        owner.declarations.any { it is KtProperty && it.name?.trim() == name } ||
            owner.primaryConstructorParameters.any { it.hasValOrVar() && it.name?.trim() == name } ||
            owner.companionObjects.any { companion ->
                companion.declarations.any { it is KtProperty && it.name?.trim() == name }
            }

    var current: PsiElement? = element.parent

    while (current != null) {
        if (current is KtClassOrObject && declares(current)) {
            return true
        }
        current = current.parent
    }

    return false
}

internal fun hasLocalFunctionShadow(
    element: KtElement,
    name: String
): Boolean {
    return precedingLexicalDeclarations(
        element = element,
        name = name,
        predicate = { declaration ->
            declaration is KtNamedFunction
        }
    )
}

internal fun hasLocalValueShadow(
    element: KtElement,
    name: String
): Boolean {
    return precedingLexicalDeclarations(
        element = element,
        name = name,
        requireEnded = true,
        predicate = { declaration ->
            declaration is KtProperty ||
                declaration is KtDestructuringDeclaration
        }
    )
}

// CR02-K3: the innermost visible local value `name` (declared in an
// enclosing block, ENDING before the call) -- its declared type text,
// or the initializer's evident kind for an untyped local.
internal fun localValueShadowType(
    element: KtElement,
    name: String
): String? {
    val callOffset = element.textRange.startOffset
    var current: PsiElement? = element.parent

    while (current != null) {
        if (current is KtBlockExpression) {
            var found: KtDeclaration? = null
            for (statement in current.statements) {
                if (statement.textRange.startOffset >= callOffset) {
                    break
                }
                if (statement.textRange.endOffset > callOffset) {
                    continue
                }
                if (statement is KtProperty && statement.name?.trim() == name) {
                    found = statement
                } else if (
                    statement is KtDestructuringDeclaration &&
                    statement.entries.any { it.name?.trim() == name }
                ) {
                    found = statement
                }
            }
            if (found is KtProperty) {
                val typeText = found.typeReference?.text?.trim()
                if (!typeText.isNullOrEmpty()) {
                    return typeText
                }
                return when (found.initializer) {
                    is KtLambdaExpression -> "<lambda>"
                    is KtCallableReferenceExpression -> "<callable_reference>"
                    is KtStringTemplateExpression, is KtConstantExpression -> "<literal>"
                    else -> "<unknown>"
                }
            }
            if (found != null) {
                return "<unknown>"
            }
        }

        current = current.parent
    }

    return null
}

internal fun precedingLexicalDeclarations(
    element: KtElement,
    name: String,
    requireEnded: Boolean = false,
    predicate: (KtDeclaration) -> Boolean
): Boolean {
    val callOffset = element.textRange.startOffset
    var current: PsiElement? = element.parent

    while (current != null) {
        if (current is KtBlockExpression) {
            for (statement in current.statements) {
                if (statement.textRange.startOffset >= callOffset) {
                    break
                }
                // CR02-K3: a local value is not in scope inside its own
                // declaration (`val x = x()` calls the outer `x`).
                if (requireEnded && statement.textRange.endOffset > callOffset) {
                    continue
                }

                when (statement) {
                    is KtDeclaration -> {
                        if (
                            predicate(statement) &&
                            declarationMatchesName(statement, name)
                        ) {
                            return true
                        }
                    }

                    is KtDestructuringDeclaration -> {
                        if (
                            predicate(statement) &&
                            statement.entries.any {
                                it.name?.trim() == name
                            }
                        ) {
                            return true
                        }
                    }
                }
            }
        }

        current = current.parent
    }

    return false
}

internal fun hasPropertyShadow(
    element: KtElement,
    name: String
): Boolean {
    var current: PsiElement? = element.parent

    while (current != null) {
        when (current) {
            is KtFile -> {
                if (
                    current.declarations.any { declaration ->
                        declaration is KtProperty &&
                            declaration.name?.trim() == name
                    }
                ) {
                    return true
                }
            }

            is KtClassOrObject -> {
                if (
                    current.declarations.any { declaration ->
                        declaration is KtProperty &&
                            declaration.name?.trim() == name
                    }
                ) {
                    return true
                }
            }
        }

        current = current.parent
    }

    return false
}

internal fun hasConsumerDeclarationShadow(
    element: KtElement,
    name: String
): Boolean {
    var current: PsiElement? = element.parent

    while (current != null) {
        val declarations = when (current) {
            is KtFile -> current.declarations
            is KtClassOrObject -> current.declarations
            else -> emptyList()
        }

        if (
            declarations.any { declaration ->
                declarationMatchesName(declaration, name) &&
                    declaration !is KtProperty
            }
        ) {
            return true
        }

        current = current.parent
    }

    return false
}

internal fun declarationMatchesName(
    declaration: KtDeclaration,
    name: String
): Boolean {
    return when (declaration) {
        is KtNamedDeclaration -> declaration.name?.trim() == name
        is KtDestructuringDeclaration -> declaration.entries.any {
            it.name?.trim() == name
        }
        else -> false
    }
}
