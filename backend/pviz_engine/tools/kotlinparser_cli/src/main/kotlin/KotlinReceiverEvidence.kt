// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Receiver/type evidence for calls: signatures, literals, implicit and lambda receivers.

/** Ordered, normalized parameter signature "(T1,T2,...)". See the
 * KotlinFunction.signature doc comment in Models.kt for the rendering
 * rules; the output never contains '.', '#', '::' or '->'. */
internal fun signatureOf(fn: KtNamedFunction): String {
    val parts = fn.valueParameters.map { parameter ->
        val base = normalizedTypeOf(parameter.typeReference?.typeElement)
        if (parameter.isVarArg) "$base*" else base
    }
    return parts.joinToString(prefix = "(", postfix = ")", separator = ",")
}

internal fun normalizedTypeOf(element: KtTypeElement?): String {
    return when (element) {
        null -> "_"
        is KtNullableType -> normalizedTypeOf(element.innerType) + "?"
        is KtFunctionType -> {
            val arity = element.parameters.size + (if (element.receiver != null) 1 else 0)
            val suspend = element.parent?.let { parent ->
                (parent as? KtTypeReference)?.hasModifier(KtTokens.SUSPEND_KEYWORD)
            } ?: false
            (if (suspend) "SuspendFunction" else "Function") + arity
        }
        is KtUserType -> {
            val segments = mutableListOf<String>()
            var current: KtUserType? = element
            while (current != null) {
                current.referencedName?.trim()?.let { segments.add(it) }
                current = current.qualifier
            }
            segments.asReversed().joinToString("_").ifBlank { "_" }
        }
        else -> element.text.replace(Regex("""[^A-Za-z0-9_?*]"""), "_").ifBlank { "_" }
    }
}

/** Static receiver type evidence (type text, proof kind) for the
 * receiver of a qualified call, or null when not provable by purely
 * local syntactic rules. Never resolves names -- Python does that. */
internal fun receiverTypeEvidence(
    receiver: KtExpression,
    call: KtCallExpression
): Pair<String, String>? {
    literalTypeOf(receiver)?.let { return it }

    when (receiver) {
        is KtParenthesizedExpression -> {
            val inner = receiver.expression ?: return null
            return receiverTypeEvidence(inner, call)
        }

        is KtCallExpression -> {
            val callee = receiver.calleeExpression as? KtNameReferenceExpression ?: return null
            val name = callee.getReferencedName().trim()
            val enclosing = receiver.parent as? KtQualifiedExpression
            if (enclosing != null && enclosing.selectorExpression == receiver) return null
            if (name.firstOrNull()?.isUpperCase() != true) return null
            return name to "constructor_call"
        }

        is KtThisExpression -> {
            if (receiver.getLabelName() != null) return null
            return thisReceiverEvidence(call)
        }

        is KtNameReferenceExpression -> {
            val name = receiver.getReferencedName().trim()
            if (name.isBlank()) return null
            val found = lexicalTypeOfName(call, name) ?: return null
            if (hasSmartCastRisk(call, name)) return null
            return found
        }

        else -> return null
    }
}

internal fun literalTypeOf(expr: KtExpression?): Pair<String, String>? {
    return when (expr) {
        is KtStringTemplateExpression -> "String" to "string_literal"
        is KtConstantExpression -> {
            val text = expr.text.trim()
            when (expr.node.elementType) {
                org.jetbrains.kotlin.KtNodeTypes.BOOLEAN_CONSTANT -> "Boolean" to "boolean_literal"
                org.jetbrains.kotlin.KtNodeTypes.CHARACTER_CONSTANT -> "Char" to "char_literal"
                org.jetbrains.kotlin.KtNodeTypes.INTEGER_CONSTANT -> when {
                    text.contains('u') || text.contains('U') -> null
                    text.endsWith("L") || text.endsWith("l") -> "Long" to "long_literal"
                    else -> "Int" to "int_literal"
                }
                org.jetbrains.kotlin.KtNodeTypes.FLOAT_CONSTANT -> if (text.endsWith("f") || text.endsWith("F")) {
                    "Float" to "float_literal"
                } else {
                    "Double" to "double_literal"
                }
                else -> null
            }
        }
        else -> null
    }
}

/** PVIZ-097 (PASS-30): implicit `this` for an unqualified call. Same
 * structural walk as thisReceiverEvidence (no lambda / object literal /
 * class between the call and its nearest named function), restricted to
 * a direct member function WITHOUT an extension receiver of a named
 * class/object that is itself not local (every ancestor of the owner up
 * to the file is a class body / class / object / file). */
internal fun implicitReceiverEvidence(call: KtCallExpression): String? {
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
    return if (isDirectMemberOfNamedClass(function)) "this_class" else null
}

/** `function` is a direct member WITHOUT an extension receiver of a
 * named class/object that is itself not local (every ancestor of the
 * owner up to the file is a class body / class / object / file). */
internal fun isDirectMemberOfNamedClass(function: KtNamedFunction): Boolean {
    if (function.receiverTypeReference != null) return false
    val body = function.parent as? KtClassBody ?: return false
    val owner = body.parent as? KtClassOrObject ?: return false
    if (owner.name.isNullOrBlank() || owner is KtEnumEntry) return false
    var up: PsiElement? = owner.parent
    while (up != null && up !is KtFile) {
        if (up !is KtClassBody && up !is KtClassOrObject) return false
        if (up is KtObjectDeclaration && up.isObjectLiteral()) return false
        if (up is KtEnumEntry) return false
        up = up.parent
    }
    return true
}

/** PVIZ-211 (PASS-74): a class-body property (initializer/delegate), a
 * property accessor, an `init` block or a secondary constructor. */
internal fun isMemberInitializerContainer(element: PsiElement): Boolean = when (element) {
    is KtPropertyAccessor -> element.property.parent is KtClassBody
    is KtProperty -> element.parent is KtClassBody
    is KtClassInitializer, is KtSecondaryConstructor -> true
    else -> false
}

/** The innermost member initializer container of `element` when no
 * named function and no classifier lies between them, else null. */
internal fun memberInitializerContainerOf(element: PsiElement): PsiElement? {
    var current: PsiElement? = element.parent
    while (current != null && current !is KtFile) {
        if (isMemberInitializerContainer(current)) return current
        if (current is KtNamedFunction || current is KtClassOrObject) return null
        current = current.parent
    }
    return null
}

/** `container` (see isMemberInitializerContainer) belongs directly to a
 * named, non-local class/object (the isDirectMemberOfNamedClass rules). */
internal fun isDirectInitializerOfNamedClass(container: PsiElement): Boolean {
    val member: PsiElement = if (container is KtPropertyAccessor) container.property else container
    val body = member.parent as? KtClassBody ?: return false
    val owner = body.parent as? KtClassOrObject ?: return false
    if (owner.name.isNullOrBlank() || owner is KtEnumEntry) return false
    var up: PsiElement? = owner.parent
    while (up != null && up !is KtFile) {
        if (up !is KtClassBody && up !is KtClassOrObject) return false
        if (up is KtObjectDeclaration && up.isObjectLiteral()) return false
        if (up is KtEnumEntry) return false
        up = up.parent
    }
    return true
}

/** PVIZ-211 (PASS-74): see KotlinFunction.function_type_parameters. */
internal fun functionTypeParametersOf(fn: KtNamedFunction): List<String> {
    val out = mutableListOf<String>()
    fn.valueParameters.forEachIndexed { i, parameter ->
        var element: KtTypeElement? = parameter.typeReference?.typeElement
        while (element is KtNullableType) element = element.innerType
        if (element is KtFunctionType) {
            out.add("$i:" + (cleanTypeText(element.receiverTypeReference?.text) ?: ""))
        }
    }
    return out
}

/** PVIZ-212 (PASS-74): declaration record of a local classifier's own
 * member function, fq_name "<classifier id>.<name>". */
internal fun localMemberFunctionOf(decl: KtNamedFunction, ownerId: String): KotlinFunction {
    val name = decl.name!!.trim()
    val valueParams = decl.valueParameters
    return KotlinFunction(
        name = name,
        visibility = visibilityOf(decl),
        fq_name = "$ownerId.$name",
        return_type = cleanTypeText(decl.typeReference?.text),
        parameter_types = valueParams.mapNotNull { cleanTypeText(it.typeReference?.text) }.distinct().sorted(),
        is_top_level = false,
        is_member = true,
        is_suspend = decl.hasModifier(KtTokens.SUSPEND_KEYWORD),
        is_operator = decl.hasModifier(KtTokens.OPERATOR_KEYWORD),
        is_infix = decl.hasModifier(KtTokens.INFIX_KEYWORD),
        annotations = annotationsOf(decl),
        signature = signatureOf(decl),
        simple_name = name,
        parameter_count = valueParams.size,
        required_parameter_count = valueParams.count { !it.hasDefaultValue() && !it.isVarArg },
        has_vararg = valueParams.any { it.isVarArg },
        is_override = decl.hasModifier(KtTokens.OVERRIDE_KEYWORD),
        function_type_parameters = functionTypeParametersOf(decl),
        value_parameter_names = valueParams.map { it.name?.trim() ?: "" },
        value_parameter_types = valueParams.map { cleanTypeText(it.typeReference?.text) ?: "" },
        type_parameter_names = decl.typeParameters.mapNotNull { it.name?.trim()?.takeIf { n -> n.isNotBlank() } }.sorted()
    )
}

/** PVIZ-168 / PVIZ-170 (PASS-67): an object literal, or a classifier
 * declared inside a function, property, initializer, accessor, lambda
 * or object literal -- i.e. one without a KotlinDeclaration record. */
internal fun isLocalClassifierDecl(decl: KtClassOrObject): Boolean {
    if (decl is KtObjectDeclaration && decl.isObjectLiteral()) return true
    var current: PsiElement? = decl.parent
    while (current != null && current !is KtFile) {
        when (current) {
            is KtNamedFunction, is KtProperty, is KtPropertyAccessor, is KtClassInitializer,
            is KtSecondaryConstructor, is KtObjectLiteralExpression, is KtLambdaExpression -> return true
        }
        current = current.parent
    }
    return false
}

/** PVIZ-211 (PASS-74): the call a lambda is an argument of (trailing or
 * parenthesized, optionally labeled), or null. */
internal fun lambdaHostCallOf(lambda: KtLambdaExpression): KtCallExpression? {
    var arg: PsiElement = lambda
    while (arg.parent is KtLabeledExpression || arg.parent is KtParenthesizedExpression) {
        arg = arg.parent
    }
    return when (val p = arg.parent) {
        is KtLambdaArgument -> p.parent as? KtCallExpression
        is KtValueArgument -> (p.parent as? KtValueArgumentList)?.parent as? KtCallExpression
        else -> null
    }
}

/** `name` / `.name` of the call a lambda is an argument of (trailing or
 * parenthesized, optionally labeled), "" when not a simple named call. */
internal fun lambdaHostOf(lambda: KtLambdaExpression): String {
    var arg: PsiElement = lambda
    while (arg.parent is KtLabeledExpression || arg.parent is KtParenthesizedExpression) {
        arg = arg.parent
    }
    val call: KtCallExpression = when (val p = arg.parent) {
        is KtLambdaArgument -> p.parent as? KtCallExpression
        is KtValueArgument -> (p.parent as? KtValueArgumentList)?.parent as? KtCallExpression
        else -> null
    } ?: return ""
    val name = (call.calleeExpression as? KtNameReferenceExpression)?.getReferencedName()?.trim()
    if (name.isNullOrBlank()) return ""
    val qualified = (call.parent as? KtQualifiedExpression)?.selectorExpression == call
    return if (qualified) ".$name" else name
}

/** PVIZ-096 (PASS-30): `name` is declared as a local class/object in a
 * block enclosing `element` (anywhere in that block -- conservative). */
/** PVIZ-220 (PASS-82): the LOCAL named class `name` visible at
 * `element` -- declared as a statement of an enclosing block before
 * it (innermost block wins); null for anything else (an object, an
 * interface, a non-local or later declaration). */
internal fun visibleLocalClassOf(element: KtElement, name: String): KtClass? {
    val offset = element.textRange.startOffset
    var current: PsiElement? = element.parent
    while (current != null && current !is KtFile) {
        if (current is KtBlockExpression) {
            val hit = current.statements.lastOrNull {
                it is KtClassOrObject && it.name?.trim() == name && it.textRange.endOffset <= offset
            }
            if (hit != null) return (hit as? KtClass)?.takeIf { !it.isInterface() }
            if (current.statements.any { it is KtClassOrObject && it.name?.trim() == name }) return null
        }
        current = current.parent
    }
    return null
}

/** PVIZ-220 (PASS-82): `container` (isMemberInitializerContainer)
 * belongs directly to a local classifier's body. */
internal fun isLocalClassifierInitializer(container: PsiElement): Boolean {
    val member: PsiElement = if (container is KtPropertyAccessor) container.property else container
    val owner = (member.parent as? KtClassBody)?.parent as? KtClassOrObject ?: return false
    return isLocalClassifierDecl(owner)
}

/** PVIZ-220 (PASS-82): see Models.kt implicit_receiver_barrier_args. */
internal fun lambdaArgumentSlotOf(lambda: KtLambdaExpression): String {
    var arg: PsiElement = lambda
    while (arg.parent is KtLabeledExpression || arg.parent is KtParenthesizedExpression) {
        arg = arg.parent
    }
    return when (val p = arg.parent) {
        is KtLambdaArgument -> "t"
        is KtValueArgument -> {
            val named = p.getArgumentName()?.asName?.asString()?.trim()
            if (!named.isNullOrBlank()) return "n:$named"
            val list = p.parent as? KtValueArgumentList ?: return ""
            val args = list.arguments
            val i = args.indexOf(p)
            if (i < 0 || args.take(i + 1).any { it.isNamed() || it.getSpreadElement() != null }) "" else "$i"
        }
        else -> ""
    }
}

internal fun hasLocalClassifierShadow(element: KtElement, name: String): Boolean {
    var current: PsiElement? = element.parent
    while (current != null && current !is KtFile) {
        if (current is KtBlockExpression) {
            if (current.statements.any { it is KtClassOrObject && it.name?.trim() == name }) return true
        }
        current = current.parent
    }
    return false
}
