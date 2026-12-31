// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Structurally proven factory/producer evidence (moved out of KotlinExtractor).

/**
 * Collect callable evidence consumed by two downstream routes:
 *
 * 1. The original v1 wildcard-gated package resolution, which only
 *    ever looks at records with `is_unqualified_direct_call = true`
 *    and simple, lower-case, syntactically unqualified call names,
 *    together with the consumer-side shadowing flags so the Python
 *    resolver can reject unsafe candidates. This method does not
 *    resolve calls itself.
 * 2. PViz Pass 8 (PVIZ-038): the function-level call graph, which
 *    additionally needs (a) qualified calls (`receiver.call()`,
 *    `this.call()`, `super.call()`) and (b) the enclosing
 *    function/class identity of every call site (caller_function_fq /
 *    caller_class_fq). Both are additive fields/records -- route 1's
 *    existing filtering behavior (ignoring anything with
 *    `is_unqualified_direct_call = false`) is unchanged.
 *
 * Still excluded here: callable references and operator/invoke
 * dispatch, and any semantic overload/extension/receiver resolution
 * (that happens downstream, conservatively, in the Python resolver).
 */
/**
 * PVIZ-067 (PASS-19): decide whether `decl`'s body structurally proves a
 * single, unambiguous constructed type across every reachable return
 * (expression-body value, or every `return` in a block body) -- the
 * same agree-or-drop discipline java_call_graph.py's Java resolver
 * uses. Never guesses from the function's own name: only a bare,
 * capitalized, unqualified call expression (`Name(...)`) -- the same
 * syntactic shape `collectCallReferences` already tags
 * "constructor_like_call" -- or a once-assigned, never-reassigned
 * local `val`/`var` initialized that way, counts as evidence.
 * Resolution of `type_simple` to a concrete (file, class) happens in
 * Python, reusing the same same-package/import identity index
 * kotlin_call_graph.py already builds for call resolution.
 */
internal fun inferProducerHint(
    decl: KtNamedFunction,
    fqName: String?
): KotlinProducerHint? {
    if (fqName == null) return null

    val genericNames = mutableSetOf<String>()
    decl.typeParameters.forEach { it.name?.let { n -> genericNames.add(n) } }
    (decl.parent as? KtClassOrObject)?.typeParameters?.forEach {
        it.name?.let { n -> genericNames.add(n) }
    }

    fun classifyConstruct(expr: KtExpression?): String? {
        val call = expr as? KtCallExpression ?: return null
        val qualified = call.parent as? KtQualifiedExpression
        if (qualified != null && qualified.selectorExpression == call) return null
        val callee = call.calleeExpression as? KtNameReferenceExpression ?: return null
        val name = callee.getReferencedName().trim()
        if (name.isEmpty() || !name.first().isUpperCase()) return null
        return name
    }

    if (!decl.hasBlockBody()) {
        val typeSimple = classifyConstruct(decl.bodyExpression) ?: return null
        if (genericNames.contains(typeSimple)) return null
        return KotlinProducerHint(fqName, typeSimple, "direct_return")
    }

    val block = decl.bodyBlockExpression ?: return null

    fun terminates(e: KtExpression?): Boolean = when (e) {
        null -> false
        is KtBlockExpression -> e.statements.lastOrNull()?.let { terminates(it) } ?: false
        is KtReturnExpression -> true
        is KtIfExpression -> {
            val elseBranch = e.`else`
            elseBranch != null && terminates(e.then) && terminates(elseBranch)
        }
        else -> false
    }

    if (!terminates(block)) return null

    class BodyScopeCollector : KtTreeVisitorVoid() {
        val properties = mutableListOf<KtProperty>()
        val assigns = mutableListOf<KtBinaryExpression>()
        val returns = mutableListOf<KtReturnExpression>()

        override fun visitProperty(property: KtProperty) {
            properties.add(property)
            super.visitProperty(property)
        }

        override fun visitBinaryExpression(expression: KtBinaryExpression) {
            assigns.add(expression)
            super.visitBinaryExpression(expression)
        }

        override fun visitReturnExpression(expression: KtReturnExpression) {
            returns.add(expression)
            super.visitReturnExpression(expression)
        }

        override fun visitNamedFunction(function: KtNamedFunction) {
            // Do not descend into a nested/local function's own scope.
        }

        override fun visitLambdaExpression(lambdaExpression: KtLambdaExpression) {
            // Do not descend into a closure's independent control flow.
        }

        override fun visitClassOrObject(classOrObject: KtClassOrObject) {
            // Do not descend into a local/anonymous class or object body.
        }
    }

    val collector = BodyScopeCollector()
    block.accept(collector)

    val localConstructed = mutableMapOf<String, String>()
    val disqualified = mutableSetOf<String>()

    for (prop in collector.properties) {
        val name = prop.name ?: continue
        val constructed = if (!prop.isVar) classifyConstruct(prop.initializer) else null
        if (constructed != null && !disqualified.contains(name) && !localConstructed.containsKey(name)) {
            localConstructed[name] = constructed
        } else {
            disqualified.add(name)
            localConstructed.remove(name)
        }
    }
    for (assign in collector.assigns) {
        if (assign.operationToken == KtTokens.EQ) {
            val target = assign.left as? KtNameReferenceExpression
            if (target != null) {
                val name = target.getReferencedName()
                disqualified.add(name)
                localConstructed.remove(name)
            }
        }
    }

    if (collector.returns.isEmpty()) return null

    var agreedType: String? = null
    var firstIsDirect = false
    collector.returns.forEachIndexed { i, rs ->
        val e = rs.returnedExpression ?: return null
        val direct = classifyConstruct(e)
        val typeSimple: String
        val isDirect: Boolean
        if (direct != null) {
            typeSimple = direct
            isDirect = true
        } else if (e is KtNameReferenceExpression) {
            val name = e.getReferencedName()
            if (disqualified.contains(name)) return null
            typeSimple = localConstructed[name] ?: return null
            isDirect = false
        } else {
            return null
        }
        if (genericNames.contains(typeSimple)) return null
        if (agreedType == null) {
            agreedType = typeSimple
        } else if (agreedType != typeSimple) {
            return null
        }
        if (i == 0) firstIsDirect = isDirect
    }
    val agreed = agreedType ?: return null
    val kind = if (collector.returns.size > 1) {
        "branch_agreement"
    } else if (firstIsDirect) {
        "direct_return"
    } else {
        "local_constructed_return"
    }
    return KotlinProducerHint(fqName, agreed, kind)
}

/** PVIZ-071 (PASS-21) bounded local receiver-binding identity: the
 * producer-call shape of a single expression, if (and only if) it is a
 * direct `f(...)` / `this.f(...)` / `Q.f(...)` call (never `super.*` or
 * any other receiver shape, matching collectCallReferences' own
 * resolvable-receiver set). Triple is (kind, name_or_null, method). */
internal fun kotlinProducerCallIdentity(expr: KtExpression?): Triple<String, String?, String>? {
    when (expr) {
        is KtCallExpression -> {
            val qualified = expr.parent as? KtQualifiedExpression
            if (qualified != null && qualified.selectorExpression == expr) return null
            val callee = expr.calleeExpression as? KtNameReferenceExpression ?: return null
            val name = callee.getReferencedName().trim()
            if (name.isEmpty()) return null
            return Triple("none", null, name)
        }
        is KtQualifiedExpression -> {
            val call = expr.selectorExpression as? KtCallExpression ?: return null
            val callee = call.calleeExpression as? KtNameReferenceExpression ?: return null
            val name = callee.getReferencedName().trim()
            if (name.isEmpty()) return null
            return when (val recv = expr.receiverExpression) {
                is KtThisExpression -> Triple("this", null, name)
                is KtNameReferenceExpression -> Triple("simple_name", recv.getReferencedName().trim(), name)
                else -> null // super / complex receiver -- not trackable.
            }
        }
        else -> return null
    }
}
