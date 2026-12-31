// SPDX-License-Identifier: AGPL-3.0-only
import org.jetbrains.kotlin.cli.jvm.compiler.KotlinCoreEnvironment
import org.jetbrains.kotlin.com.intellij.openapi.Disposable
import org.jetbrains.kotlin.com.intellij.openapi.util.Disposer
import org.jetbrains.kotlin.com.intellij.psi.PsiElement
import org.jetbrains.kotlin.config.CompilerConfiguration
import org.jetbrains.kotlin.lexer.KtTokens
import org.jetbrains.kotlin.psi.*
import java.io.File

class KotlinExtractor {
    private val disposable: Disposable = Disposer.newDisposable()

    private val environment: KotlinCoreEnvironment by lazy {
        KotlinCoreEnvironment.createForProduction(
            disposable,
            CompilerConfiguration(),
            org.jetbrains.kotlin.cli.jvm.compiler.EnvironmentConfigFiles.JVM_CONFIG_FILES
        )
    }

    fun close() {
        Disposer.dispose(disposable)
    }

    fun parseFile(file: File): KotlinParsedFile {
        return try {
            if (!file.exists() || !file.isFile) {
                return KotlinParsedFile(
                    ok = false,
                    parse_status = "missing_file",
                    file_path = file.path,
                    error = "File does not exist or is not a regular file"
                )
            }

            val suffix = file.extension.lowercase()

            if (suffix != "kt" && suffix != "kts") {
                return KotlinParsedFile(
                    ok = false,
                    parse_status = "unsupported_suffix",
                    file_path = file.path,
                    error = "Unsupported suffix: .$suffix"
                )
            }

            val text = file.readText()
            val locCode = text.lineSequence().count {
                it.trim().isNotEmpty()
            }

            val psiFile = KtPsiFactory(
                environment.project,
                markGenerated = false
            ).createFile(file.name, text)


            val collector = FileCollector(psiFile, text)
            collector.collect()
            collector.toParsedFile(file, locCode)
        } catch (e: Exception) {
            KotlinParsedFile(
                ok = false,
                parse_status = "exception",
                file_path = file.path,
                error = "${e::class.simpleName}: ${e.message}".take(500)
            )
        }
    }
}
