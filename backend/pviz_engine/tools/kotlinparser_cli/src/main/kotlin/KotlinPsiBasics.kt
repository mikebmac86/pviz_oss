// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Package/FQ-name helpers, annotation facts and type-text cleaning (moved out of KotlinExtractor).

internal data class TypeParameterScope(
    val owners: Map<String, String> = emptyMap()
) {
    fun ownerFor(name: String): String? = owners[name]

    fun withParameters(
        owner: String,
        names: Collection<String>
    ): TypeParameterScope {
        if (names.isEmpty()) return this

        val merged = owners.toMutableMap()

        for (name in names) {
            val clean = name.trim()

            if (clean.isNotBlank()) {
                // Closer declarations shadow outer generic names.
                merged[clean] = owner
            }
        }

        return TypeParameterScope(merged)
    }
}

internal fun packageNameOf(
    psiFile: KtFile,
    text: String
): String? {
    val packageNameFromPsi = psiFile.packageDirective
        ?.qualifiedName
        ?.trim()
        ?.takeIf { it.isNotBlank() }

    val packageNameFromText = Regex(
        """(?m)^\s*package\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*$"""
    ).find(text)
        ?.groupValues
        ?.getOrNull(1)
        ?.trim()
        ?.takeIf { it.isNotBlank() }

    return packageNameFromPsi ?: packageNameFromText
}

internal fun fqNameOf(
    packageName: String?,
    parts: List<String>
): String? {
    val cleanParts = parts
        .map { it.trim() }
        .filter { it.isNotBlank() }

    if (cleanParts.isEmpty()) {
        return null
    }

    val local = cleanParts.joinToString(".")

    return if (packageName.isNullOrBlank()) {
        local
    } else {
        "$packageName.$local"
    }
}

// FW-10 (pass F02): per-declaration annotation facts with members.
internal fun collectAnnotationFacts(psiFile: KtFile, imports: List<KotlinImport>): List<KotlinAnnotationFact> {
    val out = mutableListOf<KotlinAnnotationFact>()
    val text = psiFile.text
    fun lineOf(e: PsiElement): Int = text.substring(0, e.textRange.startOffset.coerceIn(0, text.length)).count { it == '\n' } + 1
    fun valueOf(raw: KtExpression?, index: Int): KotlinArg {
        var e: KtExpression? = raw
        while (e is KtParenthesizedExpression) e = e.expression
        return when (e) {
            is KtStringTemplateExpression -> {
                var partial = false
                val sb = StringBuilder()
                for (entry in e.entries) {
                    when (entry) {
                        is KtLiteralStringTemplateEntry -> sb.append(entry.text)
                        is KtEscapeStringTemplateEntry -> sb.append(entry.unescapedValue)
                        else -> { sb.append("{?}"); partial = true }
                    }
                }
                KotlinArg(index, if (partial) "template" else "string", value = sb.toString().take(256), partial = partial)
            }
            // as for call arguments (KotlinCallReferences.argOf): every constant used to be "number", so a
            // framework reading number members took `true` / `null` / 'c' as values
            is KtConstantExpression -> {
                val t = e.text
                KotlinArg(index, when {
                    t == "true" || t == "false" -> "bool"
                    t == "null" -> "null"
                    t.startsWith("'") -> "char"
                    else -> "number"
                }, value = t)
            }
            is KtClassLiteralExpression -> KotlinArg(index, "class", value = e.receiverExpression?.text)
            is KtCollectionLiteralExpression -> KotlinArg(index, "array", value = e.text.take(256))
            null -> KotlinArg(index, "other")
            else -> KotlinArg(index, "name", value = e.text.take(256))
        }
    }
    fun use(entry: KtAnnotationEntry): KotlinAnnotationUse? {
        val written = entry.typeReference?.text?.trim() ?: entry.shortName?.asString() ?: return null
        var fq: String? = null
        var src: String? = null
        if (written.contains('.')) { fq = written; src = "qualified" }
        else {
            for (imp in imports) {
                if (imp.is_wildcard) continue
                val local = imp.alias ?: imp.path.substringAfterLast('.')
                if (local == written) { fq = imp.path; src = "import"; break }
            }
        }
        val members = LinkedHashMap<String, KotlinArg>()
        var pos = 0
        for (va in entry.valueArguments.take(16)) {
            val ktArg = va as? KtValueArgument
            val nm = ktArg?.getArgumentName()?.asName?.asString()
            val key = nm ?: (if (pos == 0) "value" else "value#$pos")
            if (nm == null) pos += 1
            members[key] = valueOf(va.getArgumentExpression(), 0)
        }
        return KotlinAnnotationUse(written, fq, src, members)
    }
    fun add(kind: String, owner: String?, name: String, idx: Int?, el: KtAnnotated) {
        val uses = el.annotationEntries.mapNotNull { use(it) }
        if (uses.isNotEmpty()) out.add(KotlinAnnotationFact(kind, owner, name, idx, lineOf(el), uses))
    }
    psiFile.accept(object : KtTreeVisitorVoid() {
        override fun visitClassOrObject(c: KtClassOrObject) {
            c.fqName?.asString()?.let { fq ->
                add("type", fq, c.name ?: "<anonymous>", null, c)
                c.primaryConstructor?.let { pc ->
                    add("constructor", fq, "<init>", null, pc)
                    pc.valueParameters.forEachIndexed { i, p -> add("parameter", fq, "<init>", i, p) }
                }
            }
            super.visitClassOrObject(c)
        }
        override fun visitNamedFunction(f: KtNamedFunction) {
            val owner = (f.parent?.parent as? KtClassOrObject)?.fqName?.asString()
            val fq = f.fqName?.asString() ?: f.name ?: ""
            add("function", owner, fq, null, f)
            f.valueParameters.forEachIndexed { i, p -> add("parameter", owner, fq, i, p) }
            super.visitNamedFunction(f)
        }
        override fun visitSecondaryConstructor(c: KtSecondaryConstructor) {
            val owner = c.getContainingClassOrObject().fqName?.asString()
            add("constructor", owner, "<init>", null, c)
            c.valueParameters.forEachIndexed { i, p -> add("parameter", owner, "<init>", i, p) }
            super.visitSecondaryConstructor(c)
        }
        override fun visitProperty(p: KtProperty) {
            if (!p.isLocal) {
                val owner = (p.parent?.parent as? KtClassOrObject)?.fqName?.asString()
                add("property", owner, p.fqName?.asString() ?: p.name ?: "", null, p)
            }
            super.visitProperty(p)
        }
    })
    return out
}

internal fun annotationsOf(
    modifierListOwner: KtModifierListOwner
): List<String> {
    return modifierListOwner.annotationEntries
        .mapNotNull { it.shortName?.asString() }
        .distinct()
        .sorted()
}

internal fun visibilityOf(
    modifierListOwner: KtModifierListOwner
): String {
    val list = modifierListOwner.modifierList ?: return "public"

    return when {
        list.hasModifier(KtTokens.PRIVATE_KEYWORD) -> "private"
        list.hasModifier(KtTokens.PROTECTED_KEYWORD) -> "protected"
        list.hasModifier(KtTokens.INTERNAL_KEYWORD) -> "internal"
        list.hasModifier(KtTokens.PUBLIC_KEYWORD) -> "public"
        else -> "public"
    }
}

internal fun cleanTypeText(raw: String?): String? {
    return raw
        ?.trim()
        ?.replace("\n", " ")
        ?.replace(Regex("""\s+"""), " ")
        ?.takeIf { it.isNotBlank() }
}
