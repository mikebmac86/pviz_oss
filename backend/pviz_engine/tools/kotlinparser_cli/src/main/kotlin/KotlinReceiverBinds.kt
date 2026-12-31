// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Bounded local receiver-binding evidence (moved out of KotlinExtractor).

/** PVIZ-071 (PASS-21) entry point: for a top-level/member function with
 * a durable fq identity and a body, thread a bounded local
 * receiver-binding environment through it and emit one
 * KotlinReceiverBindRef per `local.method(...)` call site whose
 * receiver is -- at that point -- unambiguously bound to the result of
 * exactly one producer-shaped call expression. Mirrors goextract's
 * walkGoBinds / javaparser_cli's walkJavaBinds: sequential statements
 * update `env` in place; `if`/`else` branches are evaluated on
 * independent clones and merged back with agree-or-drop; anything else
 * (loops, when, try/catch) is scanned for receiver-call evidence
 * against a throwaway snapshot without propagating new bindings back to
 * the outer scope; nested lambdas/local functions/classes are never
 * descended into (no closure capture). Does not itself decide whether
 * the bound call is actually a PROVEN producer -- that join happens
 * entirely in kotlin_call_graph.py against the canonical
 * `producer_hints` evidence. */
internal fun collectReceiverBinds(
    decl: KtNamedFunction,
    fqName: String?,
    classFq: String?
): List<KotlinReceiverBindRef> {
    if (fqName == null) return emptyList()
    val out = mutableListOf<KotlinReceiverBindRef>()
    val fileText = decl.containingFile?.text

    fun lineOf(element: PsiElement?): Int? {
        val offset = element?.textRange?.startOffset ?: return null
        val text = fileText ?: return null
        if (offset < 0 || offset > text.length) return null
        return text.substring(0, offset).count { it == '\n' } + 1
    }

    fun emitIfMatches(expr: KtExpression?, env: Map<String, Triple<String, String?, String>>) {
        val qualified = expr as? KtQualifiedExpression ?: return
        val call = qualified.selectorExpression as? KtCallExpression ?: return
        val callee = call.calleeExpression as? KtNameReferenceExpression ?: return
        val recv = qualified.receiverExpression as? KtNameReferenceExpression ?: return
        val recvName = recv.getReferencedName().trim()
        val binding = env[recvName] ?: return
        out.add(
            KotlinReceiverBindRef(
                caller_function_fq = fqName,
                caller_class_fq = classFq,
                line = lineOf(qualified),
                receiver_name = recvName,
                method = callee.getReferencedName().trim(),
                producer_receiver_kind = binding.first,
                producer_receiver_name = binding.second,
                producer_method = binding.third
            )
        )
    }

    fun updateEnv(env: MutableMap<String, Triple<String, String?, String>>, name: String?, rhs: KtExpression?) {
        if (name.isNullOrBlank()) return
        val prod = kotlinProducerCallIdentity(rhs)
        if (prod != null) {
            env[name] = prod
            return
        }
        if (rhs is KtNameReferenceExpression) {
            val alias = env[rhs.getReferencedName()]
            if (alias != null) {
                env[name] = alias
                return
            }
        }
        env.remove(name)
    }

    fun blockOf(expr: KtExpression?): List<KtExpression> = when (expr) {
        null -> emptyList()
        is KtBlockExpression -> expr.statements
        else -> listOf(expr)
    }

    fun walk(stmts: List<KtExpression>, env: MutableMap<String, Triple<String, String?, String>>) {
        for (stmt in stmts) {
            when (stmt) {
                is KtProperty -> {
                    val name = stmt.name
                    val init = stmt.initializer
                    if (init != null) {
                        emitIfMatches(init, env)
                        updateEnv(env, name, init)
                    } else if (name != null) {
                        env.remove(name)
                    }
                }
                is KtBinaryExpression -> {
                    emitIfMatches(stmt.right, env)
                    if (stmt.operationToken == KtTokens.EQ) {
                        val target = stmt.left as? KtNameReferenceExpression
                        if (target != null) {
                            updateEnv(env, target.getReferencedName(), stmt.right)
                        }
                    }
                }
                is KtQualifiedExpression -> emitIfMatches(stmt, env)
                is KtReturnExpression -> emitIfMatches(stmt.returnedExpression, env)
                is KtIfExpression -> {
                    val thenEnv = HashMap(env)
                    walk(blockOf(stmt.then), thenEnv)
                    val elseEnv = HashMap(env)
                    stmt.`else`?.let { walk(blockOf(it), elseEnv) }
                    val keys = thenEnv.keys + elseEnv.keys
                    env.clear()
                    for (k in keys) {
                        val tb = thenEnv[k]
                        val eb = elseEnv[k]
                        if (tb != null && eb != null && tb == eb) env[k] = tb
                    }
                }
                is KtBlockExpression -> walk(stmt.statements, env)
                is KtNamedFunction, is KtClassOrObject -> {
                    // No durable owner identity / own independent scope
                    // -- never descend (no closure capture).
                }
                else -> {
                    // Loops, when, try/catch/finally, etc.: throwaway
                    // scan only, snapshot env, no bindings propagate out.
                    val snap = HashMap(env)
                    stmt.accept(object : KtTreeVisitorVoid() {
                        override fun visitQualifiedExpression(expression: KtQualifiedExpression) {
                            emitIfMatches(expression, snap)
                            super.visitQualifiedExpression(expression)
                        }

                        override fun visitNamedFunction(function: KtNamedFunction) {
                            // Skip local function bodies.
                        }

                        override fun visitLambdaExpression(lambdaExpression: KtLambdaExpression) {
                            // Skip closures.
                        }

                        override fun visitClassOrObject(classOrObject: KtClassOrObject) {
                            // Skip local/anonymous class or object bodies.
                        }
                    })
                }
            }
        }
    }

    if (decl.hasBlockBody()) {
        val block = decl.bodyBlockExpression ?: return emptyList()
        walk(block.statements, mutableMapOf())
    } else {
        emitIfMatches(decl.bodyExpression, mutableMapOf())
    }
    return out
}
