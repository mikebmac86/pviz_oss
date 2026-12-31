// SPDX-License-Identifier: AGPL-3.0-only
// KOTLIN-SEMANTIC-01: compiler-assisted call resolution for the Kotlin analyzer.
//
// `kotlinparser_cli --semantic --root <repo> --files-from <kt list> [--java-from <java list>] --out <jsonl>
//  [--chunk N]` runs the K1 frontend of the pinned kotlin-compiler-embeddable (the same jar this helper already
// uses for PSI) over the listed sources. Library roots are ONLY this helper's own pinned jars (kotlin-stdlib,
// kotlinx-coroutines-core) and the running JDK's runtime image: no repository build, no Gradle, no compiler
// plugins, no annotation processors, no network, no repository code executed. References to libraries that are not
// available stay unresolved (error types); analysis continues.
//
// Memory is bounded: one lazy resolve session sees every file's DECLARATIONS (resolved on demand); bodies are
// analysed per chunk of files, and the chunk's body-level trace entries (expressions, calls, references) are
// dropped after its call records are written. Declarations and type references are kept for later chunks.
// A chunk that throws is retried file by file; a file that still fails (e.g. pathological nesting) is reported in
// the summary and simply has no semantic records (the Python resolver falls back to its PSI rules).
//
// One JSON line per call expression (KtCallExpression with a name callee):
//   f (repo path), l (line), c (column), n (callee name), q (qualified), s ("r" resolved | "u" unresolved |
//   "a" ambiguous | "fv" a call of a function-typed value, t = the value's FQ), and for resolved calls (inherited
//   members reported as the declaring member, never a fake override):
//   t (target FQ), o (owner FQ), k (kind: fn | ctor | prop), src (target's repo path, or absent for library),
//   dl (target declaration line), pc (value parameter count), pt (parameter type texts, rendered short),
//   rt (extension receiver type), ab (1: abstract member), rx (1: the receiver's class is expect / actual),
//   ovn (number of repository declarations overriding the target: resolved for non-local declarations, by name for
//   local / anonymous-object ones), uo (1: the target owner's or the
//   receiver type's simple name is an unresolved explicit import of the file),
//   rxn (fork patch 0135; with x and rx: 1 when NO declaration of the receiver's class, `expect` or any `actual`,
//   has a member function or property of the callee's name, inherited ones included: the extension is then the
//   target on every platform),
//   v (1: open / abstract / interface member), x (1: extension), e (1: expect), a (1: actual; exf / exl: the
//   unique `expect` counterpart's path / line), th (1: dispatch receiver is `this` of an enclosing class),
//   jov (Java targets: number of same-name methods in the declaring class),
//   lvl (scope the target came from: "member" | "local" | "explicit_import" | "same_package" | "star_import" |
//        "default_import" | "library"), rerr (1: an enclosing implicit receiver has an error type),
//   ui (1: the file has an unresolved explicit import of this simple name), us (1: the file has an unresolved star
//   import)
//   ambiguous calls carry cand (candidate FQs). Last line: {"summary": {...}}.
import com.google.gson.Gson
import org.jetbrains.kotlin.cli.common.CLIConfigurationKeys
import org.jetbrains.kotlin.cli.common.config.addKotlinSourceRoots
import org.jetbrains.kotlin.cli.common.messages.CompilerMessageSeverity
import org.jetbrains.kotlin.cli.common.messages.CompilerMessageSourceLocation
import org.jetbrains.kotlin.cli.common.messages.MessageCollector
import org.jetbrains.kotlin.cli.jvm.compiler.EnvironmentConfigFiles
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.cli.jvm.compiler.NoScopeRecordCliBindingTrace
import org.jetbrains.kotlin.cli.jvm.compiler.TopDownAnalyzerFacadeForJVM
import org.jetbrains.kotlin.cli.jvm.config.addJavaSourceRoots
import org.jetbrains.kotlin.cli.jvm.config.addJvmClasspathRoots
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.ApiVersion
import org.jetbrains.kotlin.config.CommonConfigurationKeys
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.config.JVMConfigurationKeys
import org.jetbrains.kotlin.config.LanguageVersion
import org.jetbrains.kotlin.config.LanguageVersionSettingsImpl
import org.jetbrains.kotlin.config.languageVersionSettings
import org.jetbrains.kotlin.container.get
import org.jetbrains.kotlin.descriptors.CallableDescriptor
import org.jetbrains.kotlin.descriptors.CallableMemberDescriptor
import org.jetbrains.kotlin.descriptors.ClassDescriptor
import org.jetbrains.kotlin.descriptors.ClassKind
import org.jetbrains.kotlin.descriptors.ConstructorDescriptor
import org.jetbrains.kotlin.descriptors.DeclarationDescriptor
import org.jetbrains.kotlin.descriptors.MemberDescriptor
import org.jetbrains.kotlin.descriptors.Modality
import org.jetbrains.kotlin.descriptors.PackageFragmentDescriptor
import org.jetbrains.kotlin.descriptors.PropertyDescriptor
import org.jetbrains.kotlin.descriptors.ValueParameterDescriptor
import org.jetbrains.kotlin.psi.KtCallableReferenceExpression
import org.jetbrains.kotlin.psi.KtProperty
import org.jetbrains.kotlin.psi.Call
import org.jetbrains.kotlin.psi.KtCallExpression
import org.jetbrains.kotlin.psi.KtDeclaration
import org.jetbrains.kotlin.psi.KtFile
import org.jetbrains.kotlin.psi.KtLambdaExpression
import org.jetbrains.kotlin.psi.KtNamedFunction
import org.jetbrains.kotlin.psi.KtQualifiedExpression
import org.jetbrains.kotlin.psi.KtReferenceExpression
import org.jetbrains.kotlin.psi.KtTreeVisitorVoid
import org.jetbrains.kotlin.psi.KtTypeReference
import org.jetbrains.kotlin.resolve.BindingContext
import org.jetbrains.kotlin.resolve.BindingTraceContext
import org.jetbrains.kotlin.resolve.DescriptorToSourceUtils
import org.jetbrains.kotlin.resolve.LazyTopDownAnalyzer
import org.jetbrains.kotlin.resolve.TopDownAnalysisMode
import org.jetbrains.kotlin.resolve.calls.model.VariableAsFunctionResolvedCall
import org.jetbrains.kotlin.resolve.scopes.receivers.ExpressionReceiver
import org.jetbrains.kotlin.resolve.scopes.receivers.ImplicitClassReceiver
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.incremental.components.NoLookupLocation
import org.jetbrains.kotlin.psi.KtCallableDeclaration
import org.jetbrains.kotlin.psi.KtClassOrObject
import org.jetbrains.kotlin.psi.KtNamedDeclaration
import org.jetbrains.kotlin.psi.KtPsiUtil
import org.jetbrains.kotlin.psi.KtThisExpression
import org.jetbrains.kotlin.psi.psiUtil.getParentOfType
import org.jetbrains.kotlin.resolve.calls.util.getResolvedCall
import org.jetbrains.kotlin.resolve.DescriptorUtils
import org.jetbrains.kotlin.resolve.descriptorUtil.fqNameSafe
import org.jetbrains.kotlin.resolve.lazy.declarations.FileBasedDeclarationProviderFactory
import org.jetbrains.kotlin.types.error.ErrorUtils
import org.jetbrains.kotlin.util.slicedMap.SlicedMapImpl
import java.io.File
import java.io.Writer

object SemanticResolver {
    private val gson = Gson()

    fun run(args: List<String>): Int {
        var root: File? = null; var ktList: File? = null; var javaList: File? = null; var out: File? = null
        var chunk = 300
        var i = 0
        while (i < args.size) {
            when (args[i]) {
                "--root" -> root = File(args[++i])
                "--files-from" -> ktList = File(args[++i])
                "--java-from" -> javaList = File(args[++i])
                "--out" -> out = File(args[++i])
                "--chunk" -> chunk = args[++i].toInt().coerceIn(10, 2000)
            }
            i++
        }
        if (root == null || ktList == null || out == null) {
            System.err.println("Usage: kotlinparser_cli --semantic --root DIR --files-from LIST [--java-from LIST] --out FILE [--chunk N]")
            return 2
        }
        val rootDir = root.canonicalFile
        val kt = ktList.readLines(Charsets.UTF_8).filter { it.isNotEmpty() && it.endsWith(".kt") }.map { File(it) }
        val java = javaList?.readLines(Charsets.UTF_8)?.filter { it.isNotEmpty() && it.endsWith(".java") }?.map { File(it) } ?: emptyList()
        // Run on a thread with a large stack: deeply nested sources must not overflow the analysis.
        var rc = 1
        val worker = Thread(null, {
            rc = out.bufferedWriter(Charsets.UTF_8).use { w -> analyze(rootDir, kt, java, chunk, w) }
        }, "pviz-kotlin-semantic", 256L * 1024 * 1024)
        worker.start()
        worker.join()
        return rc
    }

    private fun relPath(rootDir: File, path: String?): String? {
        if (path == null) return null
        val f = File(path).canonicalFile
        return if (f.path.startsWith(rootDir.path + File.separator)) f.relativeTo(rootDir).path else null
    }

    private fun analyze(rootDir: File, kt: List<File>, java: List<File>, chunk: Int, w: Writer): Int {
        val t0 = System.currentTimeMillis()
        val summary = linkedMapOf<String, Any?>("kt_files" to kt.size, "java_files" to java.size, "chunk" to chunk)
        val disposable = Disposer.newDisposable()
        try {
            val cfg = CompilerConfiguration()
            cfg.put(CommonConfigurationKeys.MODULE_NAME, "pviz-semantic")
            cfg.put(CLIConfigurationKeys.MESSAGE_COLLECTOR_KEY, object : MessageCollector {
                override fun clear() {}
                override fun hasErrors() = false
                override fun report(severity: CompilerMessageSeverity, message: String, location: CompilerMessageSourceLocation?) {}
            })
            // trusted library roots: this helper's own pinned jars (never repository jars)
            val libDir = File(SemanticResolver::class.java.protectionDomain.codeSource.location.toURI()).parentFile
            val libs = libDir.listFiles()!!.filter { it.name.startsWith("kotlin-stdlib-") || it.name.startsWith("kotlinx-coroutines-core-jvm-") }
            cfg.addJvmClasspathRoots(libs)
            cfg.put(JVMConfigurationKeys.JDK_HOME, File(System.getProperty("java.home")))
            cfg.languageVersionSettings = LanguageVersionSettingsImpl(LanguageVersion.KOTLIN_1_9, ApiVersion.KOTLIN_1_9)
            cfg.addKotlinSourceRoots(kt.map { it.path })
            if (java.isNotEmpty()) cfg.addJavaSourceRoots(java)
            val env = KotlinCoreEnvironment.createForProduction(disposable, cfg, EnvironmentConfigFiles.JVM_CONFIG_FILES)
            val files = env.getSourceFiles()
            summary["source_files"] = files.size
            val trace = NoScopeRecordCliBindingTrace(env.project)
            val container = TopDownAnalyzerFacadeForJVM.createContainer(env.project, files, trace, cfg, env::createPackagePartProvider,
                { sm, ktFiles -> FileBasedDeclarationProviderFactory(sm, ktFiles) })
            val analyzer = container.get<LazyTopDownAnalyzer>()
            val pruner = TracePruner(trace)
            val expectIndex = buildExpectIndex(rootDir, files)
            val overrides = buildOverrideIndex(files, container.get<org.jetbrains.kotlin.resolve.lazy.ResolveSession>())
            lazySession = container.get<org.jetbrains.kotlin.resolve.lazy.ResolveSession>()
            classVersions = buildClassVersions(files)
            memberNameMemo.clear()
            summary["override_index"] = overrides.precise.size
            summary["expect_declarations"] = expectIndex.size
            var calls = 0; var resolved = 0; var internal = 0; var failedFiles = 0
            val failed = mutableListOf<String>()
            for (part in files.chunked(chunk)) {
                val ok = try { analyzer.analyzeDeclarations(TopDownAnalysisMode.TopLevelDeclarations, part); true }
                         catch (e: Throwable) { false }
                val analysed = if (ok) part else part.filter { f ->
                    try { analyzer.analyzeDeclarations(TopDownAnalysisMode.TopLevelDeclarations, listOf(f)); true }
                    catch (e: Throwable) { failedFiles++; if (failed.size < 50) failed.add(relPath(rootDir, f.virtualFilePath) ?: f.name); false }
                }
                for (f in analysed) {
                    try {
                        val c = emitFile(rootDir, f, trace.bindingContext, w, expectIndex, overrides)
                        calls += c[0]; resolved += c[1]; internal += c[2]
                    } catch (e: Throwable) {
                        failedFiles++; if (failed.size < 50) failed.add(relPath(rootDir, f.virtualFilePath) ?: f.name)
                    }
                }
                pruner.prune(part.toSet())
                trace.clearDiagnostics()
            }
            val rt = Runtime.getRuntime()
            summary.putAll(mapOf("calls" to calls, "resolved" to resolved, "resolved_source" to internal,
                "failed_files" to failedFiles, "failed_sample" to failed, "ms" to (System.currentTimeMillis() - t0),
                "heap_used_mib" to ((rt.totalMemory() - rt.freeMemory()) shr 20), "ok" to true))
            w.write(gson.toJson(mapOf("summary" to summary))); w.write("\n")
            return 0
        } catch (e: Throwable) {
            summary["ok"] = false
            summary["error"] = "${e::class.qualifiedName}: ${e.message}".take(500)
            w.write(gson.toJson(mapOf("summary" to summary))); w.write("\n")
            return 1
        } finally {
            Disposer.dispose(disposable)
        }
    }

    /** Drops body-level entries (expressions, calls, references) of finished files from the binding trace. */
    private class TracePruner(private val trace: BindingTraceContext) {
        private val mapField = BindingTraceContext::class.java.getDeclaredField("map").apply { isAccessible = true }
        private val implField = SlicedMapImpl::class.java.getDeclaredField("map").apply { isAccessible = true }
        fun prune(done: Set<KtFile>) {
            val sliced = mapField.get(trace)
            @Suppress("UNCHECKED_CAST")
            val m = implField.get(sliced) as MutableMap<Any, Any?>
            @Suppress("UNCHECKED_CAST")
            val fresh = m.javaClass.getDeclaredConstructor().newInstance() as MutableMap<Any, Any?>
            m.forEach { k, v ->
                val drop = when (k) {
                    is KtDeclaration, is KtTypeReference, is KtFile -> false
                    is PsiElement -> k.containingFile in done
                    is Call -> k.callElement?.containingFile in done
                    else -> false
                }
                if (!drop) fresh[k] = v
            }
            implField.set(sliced, fresh)
        }
    }

    private fun scopeLevel(d: CallableDescriptor, file: KtFile, src: String?): String {
        if (src == null) return "library"
        val owner = d.containingDeclaration
        if (owner is ClassDescriptor) return "member"
        if (owner !is PackageFragmentDescriptor) return "local"
        val fq = d.fqNameSafe.asString()
        val pkg = owner.fqName.asString()
        if (file.importDirectives.any { it.importedFqName?.asString() == fq && !it.isAllUnder }) return "explicit_import"
        if (pkg == file.packageFqName.asString()) return "same_package"
        if (file.importDirectives.any { it.isAllUnder && it.importedFqName?.asString() == pkg }) return "star_import"
        return "default_import"
    }

    private fun hasErrorImplicitReceiver(e: PsiElement, bc: BindingContext): Boolean {
        var p: PsiElement? = e.parent
        while (p != null && p !is KtFile) {
            val fd = when (p) {
                is KtLambdaExpression -> bc.get(BindingContext.FUNCTION, p.functionLiteral)
                is KtNamedFunction -> bc.get(BindingContext.FUNCTION, p)
                else -> null
            }
            val rt = fd?.extensionReceiverParameter?.type
            if (rt != null && ErrorUtils.containsErrorType(rt)) return true
            p = p.parent
        }
        return false
    }

    /** The declaration whose implementation a (fake-override) member inherits: concrete before abstract, class
     *  before interface; recursive. */
    private fun implementationOf(d: CallableMemberDescriptor): CallableMemberDescriptor {
        var cur = d
        var guard = 0
        while (cur.kind == CallableMemberDescriptor.Kind.FAKE_OVERRIDE && guard++ < 64) {
            val over = cur.overriddenDescriptors.map { it.original }
            if (over.isEmpty()) break
            cur = over.firstOrNull { it.modality != Modality.ABSTRACT && (it.containingDeclaration as? ClassDescriptor)?.kind != ClassKind.INTERFACE }
                ?: over.firstOrNull { it.modality != Modality.ABSTRACT }
                ?: over.first()
        }
        return cur
    }

    /** expect key -> (repo path, line) of `expect` declarations (top-level, or members of `expect` classes). */
    private fun expectKey(d: KtNamedDeclaration): String? {
        val fq = d.fqName?.asString() ?: return null
        val pc = (d as? KtCallableDeclaration)?.valueParameters?.size ?: -1
        return "$fq/$pc"
    }

    /** Fork patch 0135: the expect key with the WRITTEN receiver and parameter types (`fq/2/(Buffer,Long)`), so
     *  that overloads with the same parameter count (`write(ByteArray)` / `write(ByteString)`) each find their own
     *  `expect` counterpart. An `expect` and its `actual` write the same types; when they do not, the count-only
     *  key below is still tried. */
    private fun expectKeyTyped(d: KtNamedDeclaration): String? {
        val base = expectKey(d) ?: return null
        val c = d as? KtCallableDeclaration ?: return null
        val recv = c.receiverTypeReference?.text?.filter { !it.isWhitespace() } ?: ""
        return base + "/" + recv + "(" + c.valueParameters.joinToString(",") { p ->
            (p.typeReference?.text ?: "?").filter { ch -> !ch.isWhitespace() }
        } + ")"
    }

    private var expectTyped: Map<String, Pair<String, Int>> = emptyMap()

    /** Fork patch 0135: every non-local declaration of a class FQ (the `expect` class and each `actual`). */
    private var classVersions: Map<String, List<KtClassOrObject>> = emptyMap()
    private var lazySession: org.jetbrains.kotlin.resolve.lazy.ResolveSession? = null
    private val memberNameMemo = HashMap<String, Boolean>()

    private fun buildClassVersions(files: List<KtFile>): Map<String, List<KtClassOrObject>> {
        val out = HashMap<String, MutableList<KtClassOrObject>>()
        for (f in files) f.accept(object : KtTreeVisitorVoid() {
            override fun visitClassOrObject(c: KtClassOrObject) {
                super.visitClassOrObject(c)
                if (c.isLocal) return
                val fq = c.fqName?.asString() ?: return
                out.getOrPut(fq) { ArrayList() }.add(c)
            }
        })
        return out
    }

    /** true / false: some / no declaration of class `fq` has a member function or property named `name` (its
     *  resolved member scope, so inherited members of repository and library supertypes count); null: not known. */
    private fun anyVersionHasMember(fq: String, name: org.jetbrains.kotlin.name.Name): Boolean? {
        val key = fq + "#" + name.asString()
        memberNameMemo[key]?.let { return it }
        val rs = lazySession ?: return null
        val versions = classVersions[fq] ?: return null
        if (versions.isEmpty()) return null
        var out = false
        for (c in versions) {
            val cd = (try { rs.resolveToDescriptor(c) as? ClassDescriptor } catch (e: Throwable) { null }) ?: return null
            val scope = cd.unsubstitutedMemberScope
            if (scope.getContributedFunctions(name, NoLookupLocation.FROM_BACKEND).isNotEmpty() ||
                scope.getContributedVariables(name, NoLookupLocation.FROM_BACKEND).isNotEmpty()) { out = true; break }
        }
        memberNameMemo[key] = out
        return out
    }

    private fun isExpectOrActual(d: KtNamedDeclaration, token: org.jetbrains.kotlin.lexer.KtModifierKeywordToken): Boolean {
        if (d.hasModifier(token)) return true
        var c = d.getParentOfType<KtClassOrObject>(true)
        while (c != null) { if (c.hasModifier(token)) return true; c = c.getParentOfType<KtClassOrObject>(true) }
        return false
    }

    private fun buildExpectIndex(rootDir: File, files: List<KtFile>): Map<String, Pair<String, Int>> {
        val out = HashMap<String, Pair<String, Int>>()
        val dup = HashSet<String>()
        val typed = HashMap<String, Pair<String, Int>>()
        val typedDup = HashSet<String>()
        for (f in files) {
            val path = relPath(rootDir, f.virtualFilePath) ?: continue
            val doc = f.viewProvider.document
            f.accept(object : KtTreeVisitorVoid() {
                override fun visitNamedDeclaration(d: KtNamedDeclaration) {
                    super.visitNamedDeclaration(d)
                    if (d is KtCallableDeclaration && isExpectOrActual(d, KtTokens.EXPECT_KEYWORD)) {
                        val k = expectKey(d) ?: return
                        val line = (doc?.getLineNumber(d.textRange.startOffset) ?: -1) + 1
                        if (out.containsKey(k)) dup.add(k) else out[k] = path to line
                        expectKeyTyped(d)?.let { tk -> if (typed.containsKey(tk)) typedDup.add(tk) else typed[tk] = path to line }
                    }
                }
            })
        }
        dup.forEach { out.remove(it) }  // an expect key declared twice (several modules) is not attributable
        typedDup.forEach { typed.remove(it) }
        expectTyped = typed
        return out
    }

    /** Override evidence: `precise` maps a base member key (FQ / parameter count) to the number of non-local
     *  declarations overriding it (resolved lazily: declarations only, no bodies); `localNames` counts `override fun
     *  <name>` in local / anonymous classes, which cannot be resolved without their enclosing body. */
    private class OverrideIndex(val precise: Map<String, Int>, val localNames: Map<String, Int>)

    private fun memberKey(d: CallableDescriptor): String = d.fqNameSafe.asString() + "/" + d.valueParameters.size

    private fun buildOverrideIndex(files: List<KtFile>, rs: org.jetbrains.kotlin.resolve.lazy.ResolveSession): OverrideIndex {
        val precise = HashMap<String, Int>()
        val localNames = HashMap<String, Int>()
        for (f in files) f.accept(object : KtTreeVisitorVoid() {
            override fun visitNamedFunction(fn: KtNamedFunction) {
                super.visitNamedFunction(fn)
                if (!fn.hasModifier(KtTokens.OVERRIDE_KEYWORD)) return
                val name = fn.name ?: return
                val local = fn.isLocal || fn.getParentOfType<org.jetbrains.kotlin.psi.KtObjectLiteralExpression>(true) != null ||
                    fn.getParentOfType<KtClassOrObject>(true)?.isLocal == true
                val d = if (local) null else try { rs.resolveToDescriptor(fn) as? CallableMemberDescriptor } catch (e: Throwable) { null }
                if (d == null) { localNames[name] = (localNames[name] ?: 0) + 1; return }
                for (base in DescriptorUtils.getAllOverriddenDescriptors(d)) {
                    val k = memberKey(base.original)
                    precise[k] = (precise[k] ?: 0) + 1
                }
            }
        })
        return OverrideIndex(precise, localNames)
    }

    private fun emitFile(rootDir: File, f: KtFile, bc: BindingContext, w: Writer, expectIndex: Map<String, Pair<String, Int>>,
                         overrides: OverrideIndex): IntArray {
        val path = relPath(rootDir, f.virtualFilePath) ?: return intArrayOf(0, 0, 0)
        val doc = f.viewProvider.document
        val unresolvedImports = HashSet<String>()
        var unresolvedStar = false
        for (imp in f.importDirectives) {
            val ref = imp.importedReference ?: continue
            val target = generateSequence(ref as PsiElement) { (it as? KtQualifiedExpression)?.selectorExpression }
                .lastOrNull() as? KtReferenceExpression
            val ok = target != null && (bc.get(BindingContext.REFERENCE_TARGET, target) != null ||
                bc.get(BindingContext.AMBIGUOUS_REFERENCE_TARGET, target) != null)
            if (!ok) {
                if (imp.isAllUnder) unresolvedStar = true
                else (imp.aliasName ?: imp.importedFqName?.shortName()?.asString())?.let { unresolvedImports.add(it) }
            }
        }
        var calls = 0; var resolved = 0; var internal = 0
        f.accept(object : KtTreeVisitorVoid() {
            override fun visitCallExpression(expression: KtCallExpression) {
                super.visitCallExpression(expression)
                val callee = expression.calleeExpression as? KtReferenceExpression ?: return
                calls++
                val off = callee.textRange.startOffset
                val line = (doc?.getLineNumber(off) ?: -1) + 1
                val col = off - (doc?.getLineStartOffset(line - 1) ?: 0) + 1
                val qualified = (expression.parent as? KtQualifiedExpression)?.selectorExpression == expression
                val name = callee.text
                val rec = linkedMapOf<String, Any?>("f" to path, "l" to line, "c" to col, "n" to name, "q" to if (qualified) 1 else 0)
                val rc = try { expression.getResolvedCall(bc) } catch (e: Throwable) { null }
                if (rc == null) {
                    val amb = bc.get(BindingContext.AMBIGUOUS_REFERENCE_TARGET, callee)
                    if (amb != null && amb.size > 1) { rec["s"] = "a"; rec["cand"] = amb.map { it.fqNameSafe.asString() }.distinct().take(8) }
                    else rec["s"] = "u"
                } else if (rc is VariableAsFunctionResolvedCall) {
                    // a call of a function-typed VALUE (lambda parameter, local, property): never a declaration edge
                    rec["s"] = "fv"
                    val v = rc.variableCall.resultingDescriptor.original
                    rec["t"] = v.fqNameSafe.asString()
                    // accuracy overhaul (DYNAMIC): where the value comes from -- a value parameter, a property (unless its
                    // initializer is a lambda or a function reference: known code), or a local
                    rec["vk"] = when (v) {
                        is ValueParameterDescriptor -> "parameter"
                        is PropertyDescriptor -> {
                            val init = (try { DescriptorToSourceUtils.descriptorToDeclaration(v) } catch (e: Throwable) { null }
                                as? KtProperty)?.initializer?.let { KtPsiUtil.safeDeparenthesize(it) }
                            if (init is KtLambdaExpression || init is KtCallableReferenceExpression || init is KtNamedFunction) "known" else "field"
                        }
                        else -> "local"
                    }
                } else {
                    // inherited members resolve to fake overrides: report the member whose implementation is
                    // inherited (a concrete class member before an abstract / interface declaration)
                    val d = (rc.resultingDescriptor.original as? CallableMemberDescriptor)?.let { implementationOf(it) } ?: rc.resultingDescriptor.original
                    resolved++
                    rec["s"] = "r"
                    rec["t"] = d.fqNameSafe.asString()
                    val owner: DeclarationDescriptor = d.containingDeclaration
                    rec["o"] = owner.fqNameSafe.asString()
                    rec["k"] = when (d) { is ConstructorDescriptor -> "ctor"; is PropertyDescriptor -> "prop"; else -> "fn" }
                    val psi = try { DescriptorToSourceUtils.descriptorToDeclaration(d) } catch (e: Throwable) { null }
                    val src = relPath(rootDir, psi?.containingFile?.virtualFile?.path)
                    if (src != null) {
                        internal++
                        rec["src"] = src
                        psi?.containingFile?.viewProvider?.document?.let { rec["dl"] = it.getLineNumber(psi.textRange.startOffset) + 1 }
                    }
                    rec["pc"] = d.valueParameters.size
                    rec["pt"] = d.valueParameters.map { vp -> vp.varargElementType?.let { "vararg:" + it.toString().take(80) } ?: vp.type.toString().take(80) }
                    d.extensionReceiverParameter?.type?.let { rec["rt"] = it.toString().take(80) }
                    if (d is CallableMemberDescriptor && d.modality == Modality.ABSTRACT) rec["ab"] = 1
                    if (d is CallableMemberDescriptor && owner is ClassDescriptor && d !is ConstructorDescriptor &&
                        (d.modality == Modality.ABSTRACT || (d.modality != Modality.FINAL && d.modality != Modality.SEALED &&
                        (owner.kind == ClassKind.INTERFACE || owner.modality != Modality.FINAL)))) rec["v"] = 1
                    // override evidence: declarations overriding the target (resolved for named classes, objects,
                    // companions and enum entries; by name for local / anonymous-object ones)
                    val ovn = (overrides.precise[memberKey(d)] ?: 0) + (overrides.localNames[d.name.asString()] ?: 0)
                    if (ovn > 0) rec["ovn"] = ovn
                    if (d.extensionReceiverParameter != null) rec["x"] = 1
                    // the receiver's class is an expect / actual class: single-module analysis sees both, so member
                    // applicability on it is not reliable
                    val recvClass = (rc.extensionReceiver?.type ?: rc.dispatchReceiver?.type)?.constructor?.declarationDescriptor as? ClassDescriptor
                    if (recvClass != null && (recvClass.isExpect || recvClass.isActual ||
                            (DescriptorToSourceUtils.descriptorToDeclaration(recvClass) as? KtNamedDeclaration)?.let {
                                isExpectOrActual(it, KtTokens.EXPECT_KEYWORD) || isExpectOrActual(it, KtTokens.ACTUAL_KEYWORD) } == true)) rec["rx"] = 1
                    // fork patch 0135: an extension on such a class is still the target when no declaration of the
                    // class has a member of that name
                    if (rec["rx"] == 1 && recvClass != null && d.extensionReceiverParameter != null &&
                        anyVersionHasMember(recvClass.fqNameSafe.asString(), d.name) == false) rec["rxn"] = 1
                    if (d is MemberDescriptor && d.isExpect) rec["e"] = 1
                    if (d is MemberDescriptor && d.isActual) rec["a"] = 1
                    // an `actual` target (or member of an actual class): its `expect` counterpart, the static target
                    val decl = psi as? KtNamedDeclaration
                    if (decl is KtCallableDeclaration && src != null && isExpectOrActual(decl, KtTokens.ACTUAL_KEYWORD)) {
                        rec["a"] = 1
                        (expectKeyTyped(decl)?.let { expectTyped[it] } ?: expectKey(decl)?.let { expectIndex[it] })
                            ?.let { (ef, el) -> rec["exf"] = ef; rec["exl"] = el }
                    }
                    if (decl is KtCallableDeclaration && src != null && isExpectOrActual(decl, KtTokens.EXPECT_KEYWORD)) rec["e"] = 1
                    // a Java target: how many same-name methods its class declares (the Java analyzer gives
                    // overloaded methods a signature-suffixed identity)
                    if (src != null && src.endsWith(".java") && owner is ClassDescriptor) {
                        rec["jov"] = owner.unsubstitutedMemberScope.getContributedFunctions(d.name, NoLookupLocation.FROM_BACKEND).size +
                            owner.staticScope.getContributedFunctions(d.name, NoLookupLocation.FROM_BACKEND).size
                    }
                    // dispatch receiver is `this` (implicit or explicit) of an enclosing class
                    // (a labelled `this@f` of an extension function is that function's receiver -- any subtype at
                    // runtime -- not the class `this`)
                    val dr = rc.dispatchReceiver
                    val thisExpr = (dr as? ExpressionReceiver)?.let { KtPsiUtil.deparenthesize(it.expression) as? KtThisExpression }
                    val classThis = dr is ImplicitClassReceiver ||
                        (thisExpr != null && bc.get(BindingContext.REFERENCE_TARGET, thisExpr.instanceReference) is ClassDescriptor)
                    if (classThis) rec["th"] = 1
                    rec["lvl"] = scopeLevel(d, f, src)
                    if (!qualified && hasErrorImplicitReceiver(expression, bc)) rec["rerr"] = 1
                    if (name in unresolvedImports) rec["ui"] = 1
                    val ownerSimple = (owner as? ClassDescriptor)?.name?.asString()
                    val recvSimple = (rc.extensionReceiver?.type ?: rc.dispatchReceiver?.type)?.constructor?.declarationDescriptor?.name?.asString()
                    if ((ownerSimple != null && ownerSimple in unresolvedImports) || (recvSimple != null && recvSimple in unresolvedImports)) rec["uo"] = 1
                    if (unresolvedStar) rec["us"] = 1
                }
                w.write(gson.toJson(rec)); w.write("\n")
            }
        })
        return intArrayOf(calls, resolved, internal)
    }
}

