// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

// Reference evidence rows and type-argument extraction.

internal fun referenceEvidence(
    raw: String?,
    sourceKind: String,
    referenceRole: String = "primary_type",
    parentReference: String? = null,
    typeArgumentDepth: Int = 0,
    typeParameterScope: TypeParameterScope = TypeParameterScope(),
    line: Int? = null,
    column: Int? = null
): KotlinReferenceEvidence? {
    val cleaned = cleanTypeText(raw) ?: return null

    val normalized = cleaned
        .removePrefix("in ")
        .removePrefix("out ")
        .trim()
        .removeSuffix("?")
        .trim()

    if (normalized.isBlank() || isNoiseRef(normalized)) {
        return null
    }

    val match = Regex(
        """[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"""
    ).find(normalized) ?: return null

    val head = match.value

    if (isKotlinKeywordOrPrimitive(head)) {
        return null
    }

    val qualified = head.takeIf { it.contains(".") }
    val base = head.substringAfterLast(".")

    val typeParameterOwner = if (qualified == null) {
        typeParameterScope.ownerFor(base)
    } else {
        null
    }

    val symbolRole = if (typeParameterOwner != null) {
        "type_parameter"
    } else {
        "type_reference"
    }

    val typeArgs = extractTopLevelTypeArguments(normalized)

    return KotlinReferenceEvidence(
        raw = cleaned,
        base_name = base.takeIf { it.isNotBlank() },
        qualified_name = qualified,
        source_kind = sourceKind,
        is_unqualified = qualified == null,
        is_eligible_for_symbol_resolution =
            isEligibleResolutionSourceKind(sourceKind),
        line = line,
        column = column,
        reference_role = referenceRole,
        parent_reference = parentReference,
        type_argument_depth = typeArgumentDepth.coerceAtLeast(0),
        symbol_role = symbolRole,
        type_parameter_owner = typeParameterOwner,
        type_arguments = typeArgs
    )
}

/**
 * Keep Level 2 type/annotation reference recovery intentionally narrow.
 *
 * A true value means the PSI extractor observed a code-level type use in
 * a position that may later be considered by the resolver. It does not
 * itself authorize edge emission: the normalization/index stage must
 * still apply package, source-set, uniqueness, and shadowing guards.
 */
internal fun isEligibleResolutionSourceKind(
    sourceKind: String
): Boolean {
    return sourceKind in setOf(
        "supertype",
        "parameter_type",
        "return_type",
        "property_type",
        "constructor_parameter_type",
        "type_constraint",
        "annotation"
    )
}

internal fun extractTopLevelTypeArguments(
    typeText: String
): List<String> {
    val start = typeText.indexOf("<")
    val end = typeText.lastIndexOf(">")

    if (start < 0 || end <= start) {
        return emptyList()
    }

    val out = mutableListOf<String>()
    var depth = 0
    var segmentStart = start + 1

    for (i in start + 1 until end) {
        when (typeText[i]) {
            '<' -> depth++
            '>' -> depth--
            ',' -> {
                if (depth == 0) {
                    cleanTypeText(
                        typeText.substring(segmentStart, i)
                    )?.let { out.add(it) }

                    segmentStart = i + 1
                }
            }
        }
    }

    cleanTypeText(
        typeText.substring(segmentStart, end)
    )?.let { out.add(it) }

    return out.distinct().sorted()
}

internal fun isNoiseRef(ref: String): Boolean {
    if (ref.isBlank()) {
        return true
    }

    if (isKotlinKeywordOrPrimitive(ref)) {
        return true
    }

    return ref in setOf(
        "?",
        "*",
        "in",
        "out",
        "where"
    )
}

internal fun isKotlinKeywordOrPrimitive(ref: String): Boolean {
    return ref in setOf(
        "Any",
        "Unit",
        "Nothing",
        "String",
        "Char",
        "Boolean",
        "Byte",
        "Short",
        "Int",
        "Long",
        "Float",
        "Double",
        "Array",
        "List",
        "MutableList",
        "Set",
        "MutableSet",
        "Map",
        "MutableMap",
        "Collection",
        "MutableCollection",
        "Iterable",
        "Sequence",
        "Pair",
        "Triple",
        "Result",
        "Throwable",
        "Exception",
        "RuntimeException",
        "Number",
        "Comparable",
        "Enum",
        "Annotation",
        "suspend",
        "fun",
        "val",
        "var",
        "class",
        "interface",
        "object",
        "enum",
        "sealed",
        "data",
        "inner",
        "open",
        "final",
        "abstract",
        "override",
        "private",
        "protected",
        "internal",
        "public",
        "import",
        "package",
        "return",
        "if",
        "else",
        "when",
        "while",
        "for",
        "do",
        "try",
        "catch",
        "finally",
        "throw",
        "true",
        "false",
        "null",
        "this",
        "super"
    )
}
