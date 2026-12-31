// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

/**
 * Collects one parsed Kotlin file's declarations, references and type evidence. Moved verbatim out of
 * KotlinExtractor.parseFile, where the collections were local variables and the collect* functions local
 * functions; they keep their names.
 */
internal class FileCollector(private val psiFile: KtFile, private val text: String) {
    val problems = mutableListOf<String>()
    val packageName = packageNameOf(psiFile, text)

    val imports = psiFile.importDirectives
        .mapNotNull { imp ->
            val path = imp.importedFqName?.asString()?.trim()

            if (path.isNullOrBlank()) {
                null
            } else {
                KotlinImport(
                    path = path,
                    alias = imp.aliasName,
                    is_wildcard = imp.isAllUnder
                )
            }
        }
        .distinctBy { Triple(it.path, it.alias, it.is_wildcard) }
        .sortedWith(
            compareBy<KotlinImport> { it.path }
                .thenBy { it.alias ?: "" }
                .thenBy { it.is_wildcard }
        )

    val importsAllRaw = imports
        .map { it.path }
        .distinct()
        .sorted()

    val fileAnnotations = psiFile.annotationEntries
        .mapNotNull { it.shortName?.asString() }
        .distinct()
        .sorted()

    val classes = mutableListOf<KotlinDeclaration>()
    val interfaces = mutableListOf<KotlinDeclaration>()
    val objects = mutableListOf<KotlinDeclaration>()
    val enums = mutableListOf<KotlinDeclaration>()
    val annotationClasses = mutableListOf<KotlinDeclaration>()
    val functions = mutableListOf<KotlinFunction>()
    val typeAliases = mutableListOf<KotlinTypeAlias>()
    val properties = mutableListOf<KotlinProperty>()
    // PVIZ-067 (PASS-19): structurally-proven factory/producer evidence.
    val producerHints = mutableListOf<KotlinProducerHint>()
    // PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
    val receiverBinds = mutableListOf<KotlinReceiverBindRef>()

    val declaredTypes = mutableSetOf<String>()
    val declaredTypesFq = mutableSetOf<String>()
    val extendsRefs = mutableSetOf<String>()
    val implementsRefs = mutableSetOf<String>()
    val refsType = mutableSetOf<KotlinReferenceEvidence>()
    val refsSupertype = mutableSetOf<KotlinReferenceEvidence>()
    val refsAnnotation = mutableSetOf<KotlinReferenceEvidence>()
    val refsQualified = mutableSetOf<KotlinReferenceEvidence>()

    lateinit var collectDeclaration:
        (KtDeclaration, List<String>, Boolean, TypeParameterScope) -> Unit

    fun typeParameterScopeFromAncestors(
        element: KtElement,
        inherited: TypeParameterScope
    ): TypeParameterScope {
        val owners = mutableListOf<KtTypeParameterListOwner>()
        var current: PsiElement? = element

        while (current != null) {
            if (current is KtTypeParameterListOwner) {
                owners.add(current)
            }

            current = current.parent
        }

        var scope = inherited

        for (owner in owners.asReversed()) {
            val ownerName = when (owner) {
                is KtNamedDeclaration -> owner.name?.trim()
                else -> null
            } ?: owner::class.simpleName ?: "anonymous"

            val names = owner.typeParameters
                .mapNotNull { it.name?.trim() }
                .filter { it.isNotBlank() }

            scope = scope.withParameters(ownerName, names)
        }

        return scope
    }

    fun sourceLocationOf(
        element: PsiElement?
    ): Pair<Int?, Int?> {
        val offset = element?.textRange?.startOffset ?: return null to null

        if (offset < 0 || offset > text.length) {
            return null to null
        }

        val line = text.substring(0, offset).count { it == '\n' } + 1
        val previousNewline = text.lastIndexOf('\n', startIndex = (offset - 1).coerceAtLeast(0))
        val column = offset - previousNewline

        return line to column
    }

    fun addReference(
        raw: String?,
        sourceKind: String,
        bucket: MutableSet<KotlinReferenceEvidence>,
        referenceRole: String = "primary_type",
        parentReference: String? = null,
        typeArgumentDepth: Int = 0,
        typeParameterScope: TypeParameterScope = TypeParameterScope(),
        sourceElement: PsiElement? = null
    ) {
        val (line, column) = sourceLocationOf(sourceElement)

        val evidence = referenceEvidence(
            raw = raw,
            sourceKind = sourceKind,
            referenceRole = referenceRole,
            parentReference = parentReference,
            typeArgumentDepth = typeArgumentDepth,
            typeParameterScope = typeParameterScope,
            line = line,
            column = column
        ) ?: return

        bucket.add(evidence)

        if (!evidence.qualified_name.isNullOrBlank()) {
            refsQualified.add(evidence)
        }
    }

    fun addNestedTypeArguments(
        typeText: String,
        sourceKind: String,
        bucket: MutableSet<KotlinReferenceEvidence>,
        typeParameterScope: TypeParameterScope,
        parentReference: String? = null,
        depth: Int = 1,
        sourceElement: PsiElement? = null
    ) {
        val directArguments = extractTopLevelTypeArguments(typeText)

        if (directArguments.isEmpty()) {
            return
        }

        for (argument in directArguments) {
            val cleanedArgument = cleanTypeText(argument) ?: continue

            addReference(
                raw = cleanedArgument,
                sourceKind = sourceKind,
                bucket = bucket,
                referenceRole = "type_argument",
                parentReference = parentReference ?: typeText,
                typeArgumentDepth = depth,
                typeParameterScope = typeParameterScope,
                sourceElement = sourceElement
            )

            addNestedTypeArguments(
                typeText = cleanedArgument,
                sourceKind = sourceKind,
                bucket = bucket,
                typeParameterScope = typeParameterScope,
                parentReference = cleanedArgument,
                depth = depth + 1,
                sourceElement = sourceElement
            )
        }
    }

    fun addTypeRef(
        raw: String?,
        sourceKind: String = "type_reference",
        typeParameterScope: TypeParameterScope = TypeParameterScope(),
        sourceElement: PsiElement? = null
    ) {
        val cleaned = cleanTypeText(raw) ?: return

        addReference(
            raw = cleaned,
            sourceKind = sourceKind,
            bucket = refsType,
            typeParameterScope = typeParameterScope,
            sourceElement = sourceElement
        )

        addNestedTypeArguments(
            typeText = cleaned,
            sourceKind = sourceKind,
            bucket = refsType,
            typeParameterScope = typeParameterScope,
            sourceElement = sourceElement
        )
    }

    fun collectTypeConstraints(
        owner: KtTypeParameterListOwner,
        typeParameterScope: TypeParameterScope
    ) {
        owner.typeParameters.forEach { parameter ->
            addTypeRef(
                raw = parameter.extendsBound?.text,
                sourceKind = "type_constraint",
                typeParameterScope = typeParameterScope,
                sourceElement = parameter.extendsBound
            )
        }

        owner.typeConstraints.forEach { constraint ->
            addTypeRef(
                raw = constraint.boundTypeReference?.text,
                sourceKind = "type_constraint",
                typeParameterScope = typeParameterScope,
                sourceElement = constraint.boundTypeReference
            )
        }
    }

    fun addSupertypeRef(
        raw: String?,
        typeParameterScope: TypeParameterScope,
        sourceElement: PsiElement? = null
    ) {
        val cleaned = cleanTypeText(raw) ?: return

        addReference(
            raw = cleaned,
            sourceKind = "supertype",
            bucket = refsSupertype,
            typeParameterScope = typeParameterScope,
            sourceElement = sourceElement
        )

        addNestedTypeArguments(
            typeText = cleaned,
            sourceKind = "supertype",
            bucket = refsSupertype,
            typeParameterScope = typeParameterScope,
            sourceElement = sourceElement
        )
    }

    fun addSuperTypes(
        decl: KtClass,
        typeParameterScope: TypeParameterScope
    ): List<String> {
        val entries = decl.superTypeListEntries
            .mapNotNull { entry ->
                cleanTypeText(entry.typeReference?.text ?: entry.text)
                    ?.let { it to entry }
            }

        val out = entries
            .map { it.first }
            .distinct()
            .sorted()

        for ((superType, entry) in entries) {
            addSupertypeRef(
                raw = superType,
                typeParameterScope = typeParameterScope,
                sourceElement = entry.typeReference ?: entry
            )

            if (decl.isInterface()) {
                extendsRefs.add(superType)
            } else {
                val looksLikeInterface =
                    superType.startsWith("I") &&
                        superType.length > 1 &&
                        superType[1].isUpperCase()

                if (looksLikeInterface) {
                    implementsRefs.add(superType)
                } else {
                    extendsRefs.add(superType)
                }
            }
        }

        return out
    }

    fun addDeclaredType(name: String, fqName: String?) {
        declaredTypes.add(name)

        if (!fqName.isNullOrBlank()) {
            declaredTypesFq.add(fqName)
        }
    }

    fun collectFunction(
        decl: KtNamedFunction,
        ownerParts: List<String>,
        isTopLevel: Boolean,
        inheritedScope: TypeParameterScope
    ) {
        val name = decl.name?.trim()

        if (name.isNullOrBlank()) {
            return
        }

        val receiverType = cleanTypeText(
            decl.receiverTypeReference?.text
        )

        val returnType = cleanTypeText(decl.typeReference?.text)

        val parameterTypes = decl.valueParameters
            .mapNotNull { cleanTypeText(it.typeReference?.text) }
            .distinct()
            .sorted()

        val displayName = if (!receiverType.isNullOrBlank()) {
            "$receiverType.$name"
        } else {
            name
        }

        val fqName = fqNameOf(packageName, ownerParts + displayName)

        val functionScope = typeParameterScopeFromAncestors(
            element = decl,
            inherited = inheritedScope
        )

        addTypeRef(
            raw = receiverType,
            sourceKind = "receiver_type",
            typeParameterScope = functionScope,
            sourceElement = decl.receiverTypeReference
        )

        addTypeRef(
            raw = returnType,
            sourceKind = "return_type",
            typeParameterScope = functionScope,
            sourceElement = decl.typeReference
        )

        decl.valueParameters.forEach { parameter ->
            addTypeRef(
                raw = cleanTypeText(parameter.typeReference?.text),
                sourceKind = "parameter_type",
                typeParameterScope = functionScope,
                sourceElement = parameter.typeReference
            )
        }

        collectTypeConstraints(decl, functionScope)

        val valueParams = decl.valueParameters
        val functionTypeParams = decl.typeParameters
            .mapNotNull { it.name?.trim() }
            .toSet()
        val receiverBase = receiverType
            ?.removeSuffix("?")
            ?.substringBefore("<")
            ?.trim()

        functions.add(
            KotlinFunction(
                name = displayName,
                visibility = visibilityOf(decl),
                fq_name = fqName,
                receiver_type = receiverType,
                return_type = returnType,
                parameter_types = parameterTypes,
                is_top_level = isTopLevel,
                is_member = !isTopLevel,
                is_extension = !receiverType.isNullOrBlank(),
                is_suspend = decl.hasModifier(KtTokens.SUSPEND_KEYWORD),
                is_operator = decl.hasModifier(KtTokens.OPERATOR_KEYWORD),
                is_infix = decl.hasModifier(KtTokens.INFIX_KEYWORD),
                annotations = annotationsOf(decl),
                signature = signatureOf(decl),
                simple_name = name,
                parameter_count = valueParams.size,
                required_parameter_count = valueParams.count {
                    !it.hasDefaultValue() && !it.isVarArg
                },
                has_vararg = valueParams.any { it.isVarArg },
                receiver_is_type_parameter = receiverBase != null &&
                    receiverBase in functionTypeParams,
                is_override = decl.hasModifier(KtTokens.OVERRIDE_KEYWORD),
                function_type_parameters = functionTypeParametersOf(decl),
                value_parameter_types = decl.valueParameters.map { cleanTypeText(it.typeReference?.text) ?: "" },
                type_parameter_names = functionScope.owners.keys.toList().sorted(),
                value_parameter_names = valueParams.map { it.name?.trim() ?: "" }
            )
        )

        if (receiverType.isNullOrBlank()) {
            inferProducerHint(decl, fqName)?.let { producerHints.add(it) }
            val classFq = if (ownerParts.isNotEmpty()) fqNameOf(packageName, ownerParts) else null
            receiverBinds.addAll(collectReceiverBinds(decl, fqName, classFq))
        }
    }

    fun collectProperty(
        decl: KtProperty,
        ownerParts: List<String>,
        isTopLevel: Boolean,
        inheritedScope: TypeParameterScope
    ) {
        val name = decl.name?.trim()

        if (name.isNullOrBlank()) {
            return
        }

        val fqName = fqNameOf(packageName, ownerParts + name)

        val propertyScope = typeParameterScopeFromAncestors(
            element = decl,
            inherited = inheritedScope
        )

        val typeRef = cleanTypeText(decl.typeReference?.text)

        addTypeRef(
            raw = typeRef,
            sourceKind = "property_type",
            typeParameterScope = propertyScope,
            sourceElement = decl.typeReference
        )

        properties.add(
            KotlinProperty(
                name = name,
                visibility = visibilityOf(decl),
                fq_name = fqName,
                type_ref = typeRef,
                is_top_level = isTopLevel,
                is_member = !isTopLevel,
                is_var = decl.isVar,
                annotations = annotationsOf(decl)
            )
        )
    }

    fun collectTypeAlias(
        decl: KtTypeAlias,
        ownerParts: List<String>,
        inheritedScope: TypeParameterScope
    ) {
        val name = decl.name?.trim()

        if (name.isNullOrBlank()) {
            return
        }

        val fqName = fqNameOf(packageName, ownerParts + name)

        val aliasScope = typeParameterScopeFromAncestors(
            element = decl,
            inherited = inheritedScope
        )

        val target = cleanTypeText(decl.getTypeReference()?.text)

        addTypeRef(
            raw = target,
            sourceKind = "type_alias",
            typeParameterScope = aliasScope,
            sourceElement = decl.getTypeReference()
        )

        collectTypeConstraints(decl, aliasScope)

        typeAliases.add(
            KotlinTypeAlias(
                name = name,
                visibility = visibilityOf(decl),
                fq_name = fqName,
                target = target,
                annotations = annotationsOf(decl),
                is_top_level = ownerParts.isEmpty(),
                is_member = ownerParts.isNotEmpty(),
                is_local = false,
                type_parameter_names = decl.typeParameters.mapNotNull { it.name?.trim()?.takeIf { n -> n.isNotBlank() } }
            )
        )

        addDeclaredType(name, fqName)
    }

    fun collectConstructorTypes(
        decl: KtClass,
        typeParameterScope: TypeParameterScope
    ) {
        decl.primaryConstructorParameters.forEach { parameter ->
            val parameterType = cleanTypeText(
                parameter.typeReference?.text
            )

            val parameterScope = typeParameterScopeFromAncestors(
                element = parameter,
                inherited = typeParameterScope
            )

            addTypeRef(
                raw = parameterType,
                sourceKind = "constructor_parameter_type",
                typeParameterScope = parameterScope,
                sourceElement = parameter.typeReference
            )
        }

        decl.secondaryConstructors.forEach { constructor ->
            constructor.valueParameters.forEach { parameter ->
                val parameterType = cleanTypeText(
                    parameter.typeReference?.text
                )

                val parameterScope = typeParameterScopeFromAncestors(
                    element = parameter,
                    inherited = typeParameterScope
                )

                addTypeRef(
                    raw = parameterType,
                    sourceKind = "constructor_parameter_type",
                    typeParameterScope = parameterScope
                )
            }
        }
    }

    fun collectClassOrObject(
        decl: KtClassOrObject,
        ownerParts: List<String>,
        isTopLevel: Boolean,
        inheritedScope: TypeParameterScope
    ) {
        when (decl) {
            is KtClass -> {
                val name = decl.name?.trim()

                if (name.isNullOrBlank()) {
                    return
                }

                val fqName = fqNameOf(packageName, ownerParts + name)

                val classScope = typeParameterScopeFromAncestors(
                    element = decl,
                    inherited = inheritedScope
                )

                val superTypes = addSuperTypes(decl, classScope)

                collectConstructorTypes(decl, classScope)
                collectTypeConstraints(decl, classScope)
                addDeclaredType(name, fqName)

                val item = KotlinDeclaration(
                    name = name,
                    visibility = visibilityOf(decl),
                    kind = when {
                        // KtEnumEntry is a KtClass in the PSI: an entry
                        // (`RED`, `GREEN { .. }`) was recorded as kind
                        // "class". It stays in `classes` (its body's members
                        // are looked up there) under its own kind, so it is
                        // neither counted as a class nor given a constructor.
                        decl is KtEnumEntry -> "enum_entry"
                        decl.isInterface() -> "interface"
                        decl.isEnum() -> "enum"
                        decl.isAnnotation() -> "annotation_class"
                        decl.isData() -> "data_class"
                        decl.isSealed() -> "sealed_class"
                        else -> "class"
                    },
                    fq_name = fqName,
                    annotations = annotationsOf(decl),
                    super_types = superTypes,
                    is_top_level = isTopLevel,
                    is_member = !isTopLevel,
                    is_local = false,
                    is_inner = decl.hasModifier(KtTokens.INNER_KEYWORD)
                )

                when {
                    decl.isAnnotation() -> annotationClasses.add(item)
                    decl.isInterface() -> interfaces.add(item)
                    decl.isEnum() -> enums.add(item)
                    else -> classes.add(item)
                }

                for (member in decl.declarations) {
                    collectDeclaration(
                        member,
                        ownerParts + name,
                        false,
                        classScope
                    )
                }
            }

            is KtObjectDeclaration -> {
                // PVIZ-081 (PASS-29): an explicitly named companion
                // (`companion object Factory`) is `C.Factory` -- Kotlin
                // has no `C.Companion` for it -- and callerContextOf()
                // already names its members' caller class that way.
                // Only an unnamed companion is `C.Companion`.
                val rawName = decl.name?.trim()?.takeIf { it.isNotBlank() }
                val displayName = rawName ?: "Companion"

                val fqName = fqNameOf(
                    packageName,
                    ownerParts + displayName
                )

                val objectScope = typeParameterScopeFromAncestors(
                    element = decl,
                    inherited = inheritedScope
                )

                val superTypeEntries = decl.superTypeListEntries
                    .mapNotNull { entry ->
                        cleanTypeText(entry.typeReference?.text ?: entry.text)
                            ?.let { it to entry }
                    }

                val superTypes = superTypeEntries
                    .map { it.first }
                    .distinct()
                    .sorted()

                superTypeEntries.forEach { (superType, entry) ->
                    addSupertypeRef(
                        raw = superType,
                        typeParameterScope = objectScope,
                        sourceElement = entry.typeReference ?: entry
                    )
                    extendsRefs.add(superType)
                }

                objects.add(
                    KotlinDeclaration(
                        name = (ownerParts + displayName)
                            .joinToString("."),
                        visibility = visibilityOf(decl),
                        kind = if (decl.isCompanion()) {
                            "companion_object"
                        } else {
                            "object"
                        },
                        fq_name = fqName,
                        annotations = annotationsOf(decl),
                        super_types = superTypes,
                        is_top_level = isTopLevel,
                        is_member = !isTopLevel,
                        is_local = false
                    )
                )

                addDeclaredType(
                    (ownerParts + displayName).joinToString("."),
                    fqName
                )

                for (member in decl.declarations) {
                    collectDeclaration(
                        member,
                        ownerParts + displayName,
                        false,
                        objectScope
                    )
                }
            }
        }
    }

    fun collectAnnotations() {
        psiFile.accept(object : KtTreeVisitorVoid() {
            override fun visitAnnotationEntry(
                annotationEntry: KtAnnotationEntry
            ) {
                val raw = annotationEntry.typeReference?.text
                    ?: annotationEntry.shortName?.asString()

                addReference(
                    raw = raw,
                    sourceKind = "annotation",
                    bucket = refsAnnotation,
                    sourceElement = annotationEntry.typeReference ?: annotationEntry
                )

                super.visitAnnotationEntry(annotationEntry)
            }
        })
    }

    fun collectTopLevelDeclaration(decl: KtDeclaration) {
        collectDeclaration(
            decl,
            emptyList(),
            true,
            TypeParameterScope()
        )
    }

    fun collect() {
        collectDeclaration = {
                decl,
                ownerParts,
                isTopLevel,
                typeParameterScope ->

            when (decl) {
                is KtClassOrObject -> {
                    collectClassOrObject(
                        decl,
                        ownerParts,
                        isTopLevel,
                        typeParameterScope
                    )
                }

                is KtNamedFunction -> {
                    collectFunction(
                        decl,
                        ownerParts,
                        isTopLevel,
                        typeParameterScope
                    )
                }

                is KtTypeAlias -> {
                    collectTypeAlias(
                        decl,
                        ownerParts,
                        typeParameterScope
                    )
                }

                is KtProperty -> {
                    collectProperty(
                        decl,
                        ownerParts,
                        isTopLevel,
                        typeParameterScope
                    )
                }

                // An `init` block and a secondary constructor declare no
                // named symbol of their own: the constructor's parameter
                // types are collected by collectConstructorTypes() and the
                // calls in either are call sites of the synthetic caller
                // `<class>.<init>` (collectCallReferences). Neither is an
                // unknown declaration, so neither makes the file "warn"
                // (they did, for every class that had one).
                is KtAnonymousInitializer, is KtSecondaryConstructor -> Unit

                // A .kts script (build.gradle.kts, ...) holds its top-level
                // contents in one KtScript: its declarations are collected
                // as top-level ones; its statements declare nothing. Every
                // script used to be "warn" (unknown_declaration:KtScript).
                is KtScript -> {
                    for (member in decl.declarations) {
                        collectDeclaration(
                            member,
                            ownerParts,
                            isTopLevel,
                            typeParameterScope
                        )
                    }
                }

                else -> {
                    problems.add(
                        "unknown_declaration:${decl::class.simpleName}"
                    )
                }
            }
        }

        for (decl in psiFile.declarations) {
            collectTopLevelDeclaration(decl)
        }

        collectAnnotations()
    }

    fun toParsedFile(file: File, locCode: Int): KotlinParsedFile {
        val localClassifiers = mutableListOf<KotlinLocalClassifier>()
        val callSites = mutableListOf<KotlinCallSite>()
        val stringConsts = mutableListOf<KotlinStringConst>()
        val refsCall = collectCallReferences(psiFile, packageName, localClassifiers, callSites, stringConsts)
        val annotationFacts = collectAnnotationFacts(psiFile, imports)

        return KotlinParsedFile(
            ok = true,
            parse_status = if (problems.isEmpty()) "ok" else "warn",
            file_path = file.path,
            package_name = packageName,
            imports = imports,
            imports_all_raw = importsAllRaw,

            classes = classes
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            interfaces = interfaces
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            objects = objects
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            enums = enums
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            annotation_classes = annotationClasses
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            // PViz Pass 8 (PVIZ-038): the dedup key includes
            // parameter_types so that true Kotlin overloads (same
            // fq_name, different signature) both survive. The call
            // graph resolver relies on seeing every overload to
            // classify an ambiguous same-name call as AMBIGUOUS
            // instead of guessing one.
            // PASS-26 (PVIZ-044): keyed on the ORDERED `signature`
            // (plus extension-ness, so an extension and a same-fq
            // member both survive) -- the sorted/deduplicated
            // `parameter_types` collapsed f(Int, Int) into f(Int).
            functions = functions
                .distinctBy { Triple(it.fq_name ?: it.name, it.receiver_type != null, it.signature ?: it.parameter_types.toString()) }
                .sortedBy { it.fq_name ?: it.name },

            type_aliases = typeAliases
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            properties = properties
                .distinctBy { it.fq_name ?: it.name }
                .sortedBy { it.fq_name ?: it.name },

            annotations = fileAnnotations,
            declared_types = declaredTypes.sorted(),
            declared_types_fq = declaredTypesFq.sorted(),
            extends = extendsRefs.sorted(),
            implements = implementsRefs.sorted(),
            refs_type = refsType.sortedWith(referenceEvidenceComparator),
            refs_supertype = refsSupertype.sortedWith(
                referenceEvidenceComparator
            ),
            refs_annotation = refsAnnotation.sortedWith(
                referenceEvidenceComparator
            ),
            refs_qualified = refsQualified.sortedWith(
                referenceEvidenceComparator
            ),
            refs_call = refsCall.sortedWith(callReferenceComparator),
            producer_hints = producerHints
                .distinctBy { Triple(it.function_fq, it.type_simple, it.evidence_kind) }
                .sortedBy { it.function_fq },
            receiver_binds = receiverBinds
                .distinct()
                .sortedWith(compareBy({ it.caller_function_fq }, { it.line ?: 0 }, { it.receiver_name }, { it.method })),
            local_classifiers = localClassifiers
                .distinctBy { it.id }
                .sortedBy { it.id },
            exports = declaredTypesFq.sorted(),
            call_sites = callSites.sortedWith(compareBy({ it.pos[0] }, { it.pos[1] })),
            annotation_facts = annotationFacts,
            string_consts = stringConsts,

            problems = problems.distinct().sorted(),
            loc_code = locCode
        )
    }
}
