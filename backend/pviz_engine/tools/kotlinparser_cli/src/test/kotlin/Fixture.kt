// SPDX-License-Identifier: AGPL-3.0-only
import java.io.File
import java.nio.file.Files
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.fail

/**
 * Fixture support: writes a Kotlin source string to a temp file, runs KotlinExtractor.parseFile on it and keeps the
 * exact text written, so expected positions ([line, start offset]) are computed from the same text the helper saw.
 */
object Fixture {
    // One KotlinCoreEnvironment for the whole test JVM: creating it is the expensive part of a parse.
    private val extractor by lazy { KotlinExtractor() }

    fun parse(source: String, fileName: String = "Fixture.kt"): Parsed {
        val text = source.trimIndent() + "\n"
        val dir = Files.createTempDirectory("pviz-kt-fixture").toFile()
        try {
            val file = File(dir, fileName)
            file.writeText(text)
            val parsed = synchronized(this) { extractor.parseFile(file) }
            return Parsed(text, parsed)
        } finally {
            dir.deleteRecursively()
        }
    }
}

class Parsed(val text: String, val file: KotlinParsedFile) {
    /** [line, offset] of the `nth` (0-based) occurrence of `needle`, plus `delta` characters. */
    fun pos(needle: String, nth: Int = 0, delta: Int = 0): List<Int> {
        var offset = -1
        repeat(nth + 1) {
            offset = text.indexOf(needle, offset + 1)
            if (offset < 0) fail("'$needle' occurrence $nth not in fixture")
        }
        offset += delta
        return listOf(text.substring(0, offset).count { it == '\n' } + 1, offset)
    }

    fun line(needle: String, nth: Int = 0): Int = pos(needle, nth)[0]

    fun sites(name: String): List<KotlinCallSite> = file.call_sites.filter { it.name == name }

    /** The single call site named `name`. */
    fun site(name: String): KotlinCallSite {
        val hits = sites(name)
        assertEquals(1, hits.size, "call sites named '$name': $hits")
        return hits[0]
    }

    /** The call site whose callee starts at the `nth` occurrence of `needle`. */
    fun siteAt(needle: String, nth: Int = 0): KotlinCallSite {
        val p = pos(needle, nth)
        return file.call_sites.firstOrNull { it.pos == p } ?: fail("no call site at $p ('$needle'): ${file.call_sites}")
    }

    fun refs(name: String): List<KotlinCallReference> = file.refs_call.filter { it.name == name }

    fun ref(name: String): KotlinCallReference {
        val hits = refs(name)
        assertEquals(1, hits.size, "refs_call named '$name': $hits")
        return hits[0]
    }

    fun facts(kind: String, name: String): List<KotlinAnnotationFact> =
        file.annotation_facts.filter { it.target_kind == kind && it.name == name }

    fun fact(kind: String, name: String, paramIndex: Int? = null): KotlinAnnotationFact {
        val hits = facts(kind, name).filter { it.param_index == paramIndex }
        assertEquals(1, hits.size, "annotation facts $kind/$name/$paramIndex: ${file.annotation_facts}")
        return hits[0]
    }
}

fun assertOk(p: Parsed) {
    assertTrue(p.file.ok, "parse failed: ${p.file.error}")
    assertEquals("ok", p.file.parse_status, "problems: ${p.file.problems}")
}
