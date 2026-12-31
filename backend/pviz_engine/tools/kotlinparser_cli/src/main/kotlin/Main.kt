// SPDX-License-Identifier: AGPL-3.0-only
import com.google.gson.GsonBuilder
import java.io.File
import kotlin.system.exitProcess

// KOTLIN-SEMANTIC-01: deeply nested sources (hundreds of nested lambdas) overflowed the default thread stack in
// the PSI visitors, so such files produced no record content. All work now runs on a thread with a large stack.
fun main(args: Array<String>) {
    var code = 0
    val worker = Thread(null, { code = runMain(args) }, "kotlinparser-main", 512L * 1024 * 1024)
    worker.start()
    worker.join()
    System.out.flush()
    exitProcess(code)
}

private fun runMain(args: Array<String>): Int {
    System.err.println("[kotlinparser_cli] ENTER args=${args.toList()}")

    // KOTLIN-SEMANTIC-01: compiler-assisted call resolution (see SemanticResolver.kt).
    if (args.isNotEmpty() && args[0] == "--semantic") {
        return SemanticResolver.run(args.drop(1))
    }

    if (args.isEmpty() || args.contains("--help") || args.contains("-h")) {
        System.err.println("Usage: kotlinparser_cli <path-to-file-or-directory> | --files-from <path-list-file>")
        return if (args.isEmpty()) 2 else 0
    }

    // PVIZ-031: bounded explicit-file batch. `--files-from <list>` parses
    // exactly the newline-separated paths in <list>, in list order, in one
    // JVM, emitting one JSONL record per listed path. Unlike directory mode it
    // never walks the filesystem, so it cannot pick up files outside the
    // caller's explicit selection.
    val filesFrom: File? =
        if (args[0] == "--files-from") {
            if (args.size < 2) {
                System.err.println("Usage: kotlinparser_cli --files-from <path-list-file>")
                return 2
            }
            File(args[1])
        } else {
            null
        }

    val input = File(if (filesFrom != null) args[1] else args[0])

    val gson = GsonBuilder()
        .disableHtmlEscaping()
        .serializeNulls()
        .create()

    System.err.println(
        "[kotlinparser_cli] input=${input.path} exists=${input.exists()} " +
            "isFile=${input.isFile} isDir=${input.isDirectory}"
    )

    val extractor = KotlinExtractor()

    try {
        if (filesFrom != null) {
            if (!filesFrom.isFile) {
                System.err.println("[kotlinparser_cli] invalid_input: --files-from list is not a file")
                return 2
            }

            System.err.println("[kotlinparser_cli] mode=file_list")

            val listed = filesFrom.readLines(Charsets.UTF_8).filter { it.isNotEmpty() }
            var success = 0
            var failed = 0

            for (path in listed) {
                val file = File(path)
                val parsed = try {
                    extractor.parseFile(file)
                } catch (e: Throwable) {
                    KotlinParsedFile(
                        ok = false,
                        parse_status = "fatal",
                        file_path = file.path,
                        error = "${e::class.qualifiedName}: ${e.message}".take(500)
                    )
                }
                println(gson.toJson(parsed))
                if (parsed.ok) success++ else failed++
            }

            System.err.println(
                "[kotlinparser_cli] file_list_done total=${listed.size} success=$success failed=$failed"
            )

            System.out.flush()
            System.err.flush()

            return if (failed == 0) 0 else 1
        }

        if (input.isFile) {
            System.err.println("[kotlinparser_cli] mode=single_file")

            val parsed = extractor.parseFile(input)
            println(gson.toJson(parsed))

            System.out.flush()
            System.err.flush()

            return if (parsed.ok) 0 else 1
        }

        if (input.isDirectory) {
            System.err.println("[kotlinparser_cli] mode=directory_batch")

            var total = 0
            var success = 0
            var failed = 0

            input.walkTopDown()
                .filter {
                    it.isFile && it.extension.lowercase() in setOf("kt", "kts")
                }
                .forEach { file ->
                    total++

                    try {
                        val parsed = extractor.parseFile(file)
                        println(gson.toJson(parsed))

                        if (parsed.ok) success++ else failed++
                    } catch (e: Throwable) {
                        failed++

                        val fallback = KotlinParsedFile(
                            ok = false,
                            parse_status = "fatal",
                            file_path = file.path,
                            error = "${e::class.qualifiedName}: ${e.message}".take(500)
                        )

                        println(gson.toJson(fallback))
                    }
                }

            System.err.println(
                "[kotlinparser_cli] batch_done total=$total success=$success failed=$failed"
            )

            System.out.flush()
            System.err.flush()

            return if (failed == 0) 0 else 1
        }

        System.err.println("[kotlinparser_cli] invalid_input: not file or directory")
        return 2

    } finally {
        System.err.println("[kotlinparser_cli] closing")
        extractor.close()
        System.err.println("[kotlinparser_cli] closed")
    }
}