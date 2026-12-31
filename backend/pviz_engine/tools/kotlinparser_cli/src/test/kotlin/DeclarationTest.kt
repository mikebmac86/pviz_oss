// SPDX-License-Identifier: AGPL-3.0-only
import java.io.File
import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** File-level facts: parse status, package, imports, declarations, functions and unqualified refs_call. */
class DeclarationTest {

    @Test
    fun `missing file and unsupported suffix are reported, not thrown`() {
        val dir = Files.createTempDirectory("pviz-kt-fixture").toFile()
        try {
            val missing = KotlinExtractor().parseFile(File(dir, "Nope.kt"))
            assertFalse(missing.ok)
            assertEquals("missing_file", missing.parse_status)

            val java = File(dir, "A.java").apply { writeText("class A {}") }
            val unsupported = KotlinExtractor().parseFile(java)
            assertFalse(unsupported.ok)
            assertEquals("unsupported_suffix", unsupported.parse_status)
            assertEquals("Unsupported suffix: .java", unsupported.error)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `kts scripts are parsed`() {
        val p = Fixture.parse("plugins { id(\"x\") }\n", fileName = "build.gradle.kts")
        assertTrue(p.file.ok)
        assertEquals("ok", p.file.parse_status)       // was "warn" (unknown_declaration:KtScript) for every script
        assertEquals(listOf("id", "plugins"), p.file.call_sites.map { it.name }.sorted())
    }

    @Test
    fun `a script's own declarations are top-level declarations`() {
        val p = Fixture.parse(
            """
            fun helper(): Int = 1
            class Local
            println(helper())
            """,
            fileName = "tool.kts"
        )
        assertEquals("ok", p.file.parse_status)
        assertEquals(listOf("helper"), p.file.functions.map { it.name })
        assertEquals(listOf("Local"), p.file.classes.map { it.name })
    }

    @Test
    fun `init blocks and secondary constructors do not make the file warn`() {
        val p = Fixture.parse(
            """
            package p
            class A(val x: Int) {
                init { println(x) }
                constructor(s: String) : this(s.length) { log(s) }
            }
            """
        )
        assertEquals("ok", p.file.parse_status)      // was "warn": unknown_declaration:KtClassInitializer / KtSecondaryConstructor
        assertEquals(listOf("A"), p.file.classes.map { it.name })
        assertEquals(listOf("log", "println"), p.file.call_sites.map { it.name }.sorted())   // calls in both are kept
    }

    @Test
    fun `package imports and loc`() {
        val p = Fixture.parse(
            """
            package com.example.app

            import kotlinx.coroutines.flow.Flow
            import java.util.*
            import com.example.other.Thing as Other

            // comment
            class A
            """
        )
        assertOk(p)
        assertEquals("com.example.app", p.file.package_name)
        assertEquals(
            listOf(
                KotlinImport("com.example.other.Thing", alias = "Other"),
                KotlinImport("java.util", is_wildcard = true),
                KotlinImport("kotlinx.coroutines.flow.Flow"),
            ),
            p.file.imports
        )
        assertEquals(listOf("com.example.other.Thing", "java.util", "kotlinx.coroutines.flow.Flow"), p.file.imports_all_raw)
        assertEquals(6, p.file.loc_code)
    }

    @Test
    fun `declarations are classified with fq names`() {
        val p = Fixture.parse(
            """
            package p

            interface Repo
            open class Base
            class Impl : Base(), Repo {
                inner class In
                companion object
            }
            object Single
            enum class Color { RED }
            annotation class Marker
            typealias Handler = (Int) -> Unit
            """
        )
        assertOk(p)
        assertEquals(listOf("p.Repo"), p.file.interfaces.map { it.fq_name })
        assertEquals(
            listOf("p.Base", "p.Impl", "p.Impl.In"),
            p.file.classes.filter { it.kind != "enum_entry" }.map { it.fq_name }
        )
        // an enum entry stays in `classes` (its body's members are looked up there) under its own kind
        assertEquals(listOf("p.Color.RED" to "enum_entry"),
                     p.file.classes.filter { it.fq_name!!.startsWith("p.Color.") }.map { it.fq_name to it.kind })
        assertTrue(p.file.classes.single { it.name == "In" }.is_inner)
        assertEquals(listOf("p.Color"), p.file.enums.map { it.fq_name })
        assertEquals(listOf("p.Marker"), p.file.annotation_classes.map { it.fq_name })
        assertTrue("p.Single" in p.file.objects.map { it.fq_name })
        assertEquals(listOf("p.Handler"), p.file.type_aliases.map { it.fq_name })
        assertEquals("(Int) -> Unit", p.file.type_aliases.single().target)
        assertEquals(listOf("Base", "Repo"), p.file.classes.single { it.name == "Impl" }.super_types.sorted())
    }

    @Test
    fun `function signatures keep order and overloads`() {
        val p = Fixture.parse(
            """
            package p

            fun f(a: Int, b: Int) {}
            fun f(a: Int) {}
            fun g(xs: List<String>?, vararg rest: kotlin.String, cb: (Int) -> Unit = {}) {}
            suspend fun String.ext(): Int = 1
            """
        )
        assertOk(p)
        val fs = p.file.functions.filter { it.name == "f" }
        assertEquals(setOf("(Int,Int)", "(Int)"), fs.map { it.signature }.toSet())
        val g = p.file.functions.single { it.name == "g" }
        assertEquals("(List?,kotlin_String*,Function1)", g.signature)
        assertEquals(3, g.parameter_count)
        assertEquals(1, g.required_parameter_count)
        assertTrue(g.has_vararg)
        assertEquals(listOf("xs", "rest", "cb"), g.value_parameter_names)
        assertEquals(listOf("2:"), g.function_type_parameters)
        val ext = p.file.functions.single { it.simple_name == "ext" }
        assertTrue(ext.is_extension)
        assertTrue(ext.is_suspend)
        assertEquals("String", ext.receiver_type)
        assertEquals("Int", ext.return_type)
    }

    @Test
    fun `unqualified refs_call distinguishes constructors and shadowing`() {
        val p = Fixture.parse(
            """
            package p

            fun helper() {}

            fun use(cb: () -> Unit) {
                helper()
                Widget(1)
                cb()
                listOf(1)
            }
            """
        )
        assertEquals("unqualified_direct_call", p.ref("helper").source_kind)
        assertTrue(p.ref("helper").shadowed_by_consumer_declaration)
        assertEquals("p.use", p.ref("helper").caller_function_fq)
        assertEquals("(Function0)", p.ref("helper").caller_signature)
        assertEquals(0, p.ref("helper").argument_count)
        assertEquals("constructor_like_call", p.ref("Widget").source_kind)
        assertEquals(1, p.ref("Widget").argument_count)
        assertTrue(p.ref("cb").shadowed_by_parameter)
        val listOf = p.ref("listOf")
        assertFalse(listOf.shadowed_by_consumer_declaration || listOf.shadowed_by_parameter ||
            listOf.shadowed_by_local_function || listOf.shadowed_by_local_value || listOf.shadowed_by_property)
        assertEquals(p.line("listOf"), listOf.line)
        assertNull(listOf.implicit_receiver_source)
    }

    @Test
    fun `qualified refs_call carries receiver type evidence`() {
        val p = Fixture.parse(
            """
            fun use(svc: Service) {
                val c = Client()
                var m = Mutable()
                svc.a()
                c.b()
                m.c()
                "x".d()
                Thing().e()
                pkg.Obj.f()
            }
            """
        )
        assertEquals("Service" to "parameter_declared_type", p.ref("a").let { it.receiver_type to it.receiver_type_source })
        assertEquals("Client" to "local_constructor_init", p.ref("b").let { it.receiver_type to it.receiver_type_source })
        assertTrue(p.ref("c").receiver_binding_mutable)
        assertTrue(p.ref("c").receiver_is_value_binding)
        assertEquals("String" to "string_literal", p.ref("d").let { it.receiver_type to it.receiver_type_source })
        assertEquals("Thing" to "constructor_call", p.ref("e").let { it.receiver_type to it.receiver_type_source })
        assertEquals("other", p.ref("f").receiver_kind)
        assertEquals("pkg.Obj", p.ref("f").receiver_qualifier)
        assertFalse(p.ref("f").receiver_is_value_binding)
    }

    @Test
    fun `smart cast risk drops the declared receiver type`() {
        val p = Fixture.parse(
            """
            fun use(x: Base) {
                if (x is Sub) x.go()
            }
            """
        )
        assertNull(p.ref("go").receiver_type)
        assertTrue(p.ref("go").receiver_is_value_binding)
        // call sites still report the declared binding
        assertEquals("parameter_declared_type", p.site("go").receiver_decl)
    }
}
