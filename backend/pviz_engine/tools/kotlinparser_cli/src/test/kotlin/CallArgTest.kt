// SPDX-License-Identifier: AGPL-3.0-only
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** KotlinArg kinds of call-site arguments (KotlinCallReferences.kt argOf). */
class CallArgTest {

    private fun args(body: String, callee: String = "f", prelude: String = ""): Pair<Parsed, List<KotlinArg>> {
        val p = Fixture.parse(prelude + "\nfun host() {\n" + body + "\n}\n")
        assertOk(p)
        return p to p.site(callee).args
    }

    @Test
    fun `plain and escaped strings`() {
        val (_, a) = args("""f("/users", "a\tbA")""")
        assertEquals(KotlinArg(0, "string", value = "/users"), a[0])
        assertEquals(KotlinArg(1, "string", value = "a\tbA"), a[1])
    }

    @Test
    fun `templates replace each substitution with a placeholder and are partial`() {
        val (_, a) = args("val id = 1\nf(\"/u/\$id/x\", \"\${a.b}-\${c}\")")
        // Phase 7: the pieces are listed too (a constant declared elsewhere is read in Python)
        assertEquals(KotlinArg(0, "template", value = "/u/{?}/x", partial = true, parts = listOf(
            KotlinArg(0, "string", value = "/u/"), KotlinArg(1, "name", name = "id", local = true),
            KotlinArg(2, "string", value = "/x"))), a[0])
        assertEquals(KotlinArg(1, "template", value = "{?}-{?}", partial = true, parts = listOf(
            KotlinArg(0, "other", value = "a.b"), KotlinArg(1, "string", value = "-"), KotlinArg(2, "name", name = "c"))), a[1])
    }

    @Test
    fun `a template or a plus of same-file constants is a string`() {
        val (_, a) = args("f(\"\$BASE/orders\", \"\${BASE}/x\", BASE + \"/y\")", prelude = "const val BASE = \"http://h\"")
        assertEquals("string" to "http://h/orders", a[0].kind to a[0].value)
        assertEquals("string" to "http://h/x", a[1].kind to a[1].value)
        assertEquals(KotlinArg(2, "string", value = "http://h/y"), a[2])
    }

    @Test
    fun `a plus with an unknown operand lists its operands`() {
        val (_, a) = args("f(Urls.BASE + \"/y\")")
        assertEquals(KotlinArg(0, "other", value = "Urls.BASE + \"/y\"", parts = listOf(
            KotlinArg(0, "other", value = "Urls.BASE"), KotlinArg(1, "string", value = "/y"))), a[0])
    }

    @Test
    fun `const vals are listed with their owner`() {
        val p = Fixture.parse(
            """
            package com.acme

            const val BASE = "http://h"
            object Urls { const val ORDERS = "${'$'}BASE/orders"; val notConst = "x" }
            class Client { companion object { const val PATH = "/p" } }
            """
        )
        assertEquals(
            listOf(
                Triple("com.acme", "BASE", "http://h"),
                Triple("com.acme.Urls", "ORDERS", "http://h/orders"),
                Triple("com.acme.Client.Companion", "PATH", "/p"),
            ),
            p.file.string_consts.map { Triple(it.owner, it.name, it.init.value) }
        )
    }

    @Test
    fun `long strings are bounded to 256 characters`() {
        val long = "x".repeat(300)
        val (_, a) = args("f(\"$long\")")
        assertEquals("x".repeat(256), a[0].value)
    }

    @Test
    fun `numbers booleans null and chars keep their source text`() {
        val (_, a) = args("f(42, 1.5, 10L, true, null, 'c')")
        assertEquals(
            listOf(
                KotlinArg(0, "number", value = "42"),
                KotlinArg(1, "number", value = "1.5"),
                KotlinArg(2, "number", value = "10L"),
                KotlinArg(3, "bool", value = "true"),
                KotlinArg(4, "null", value = "null"),
                KotlinArg(5, "char", value = "'c'"),
            ),
            a
        )
    }

    @Test
    fun `parentheses are unwrapped`() {
        val (_, a) = args("f((\"x\"), ((7)))")
        assertEquals(KotlinArg(0, "string", value = "x"), a[0])
        assertEquals(KotlinArg(1, "number", value = "7"), a[1])
    }

    @Test
    fun `identifier argument is a name`() {
        val (_, a) = args("val handler = 1\nf(handler)")
        assertEquals(KotlinArg(0, "name", name = "handler", local = true), a[0])
    }

    @Test
    fun `a spread argument is a spread, not the array's name`() {
        // `*paths` passes the elements; it used to be the plain name `paths`
        val (_, a) = args("f(*paths, \"/x\")", prelude = "val paths = arrayOf(\"/a\")")
        assertEquals(KotlinArg(0, "spread", name = "paths"), a[0])
        assertEquals(KotlinArg(1, "string", value = "/x"), a[1])
    }

    @Test
    fun `top-level const string is resolved to const_ref`() {
        val (_, a) = args("f(PATH)", prelude = "const val PATH = \"/api/v1\"")
        assertEquals(KotlinArg(0, "const_ref", value = "/api/v1", name = "PATH"), a[0])
    }

    @Test
    fun `const shadowed by a local value is a name`() {
        val (_, a) = args("val PATH = \"/other\"\nf(PATH)", prelude = "const val PATH = \"/api\"")
        assertEquals(KotlinArg(0, "name", name = "PATH", local = true), a[0])
    }

    @Test
    fun `const shadowed by a parameter is a name`() {
        val p = Fixture.parse(
            """
            const val PATH = "/api"

            fun host(PATH: String) {
                f(PATH)
            }

            fun other() {
                listOf(1).forEach { PATH -> g(PATH) }
            }
            """
        )
        assertEquals(KotlinArg(0, "name", name = "PATH", local = true), p.site("f").args[0])
        assertEquals(KotlinArg(0, "name", name = "PATH", local = true), p.site("g").args[0])
    }

    @Test
    fun `const shadowed by a member property of an enclosing class is a name`() {
        // Kotlin resolves the class's own PATH first; the top-level value "/api" used to be reported as const_ref
        val p = Fixture.parse(
            """
            const val PATH = "/api"

            class Body { val PATH = "/body"; fun a() { f(PATH) } }
            class Ctor(val PATH: String) { fun b() { g(PATH) } }
            class Comp { companion object { const val PATH = "/c" }; fun c() { h(PATH) } }
            class Outer { val PATH = "/o"; inner class In { fun d() { k(PATH) } } }
            class Free { fun e() { m(PATH) } }
            """
        )
        for (site in listOf("f", "g", "h", "k")) {
            val a = p.site(site).args[0]
            assertEquals("name" to "PATH", a.kind to a.name, site)
        }
        assertEquals(KotlinArg(0, "const_ref", value = "/api", name = "PATH"), p.site("m").args[0])
    }

    @Test
    fun `non-const, templated or duplicated top-level vals are not const_ref`() {
        val p = Fixture.parse(
            """
            val PLAIN = "/a"
            const val TPL = "/b${'$'}{X}"
            const val X = "x"

            fun host() {
                f(PLAIN, TPL, X)
            }
            """
        )
        val a = p.site("f").args
        assertEquals(KotlinArg(0, "name", name = "PLAIN"), a[0])
        assertEquals(KotlinArg(1, "name", name = "TPL"), a[1])
        assertEquals(KotlinArg(2, "const_ref", value = "x", name = "X"), a[2])
    }

    @Test
    fun `callable references keep name and receiver text`() {
        val (_, a) = args("f(::handle, Foo::bar, this::baz)")
        assertEquals(KotlinArg(0, "callable_ref", name = "handle"), a[0])
        assertEquals(KotlinArg(1, "callable_ref", name = "bar", receiver = "Foo"), a[1])
        assertEquals(KotlinArg(2, "callable_ref", name = "baz", receiver = "this"), a[2])
    }

    @Test
    fun `lambdas carry their ordinal in the enclosing function and their params`() {
        val p = Fixture.parse(
            """
            fun host() {
                a({ x -> x })
                b { y, z -> c(1) { } }
                d(2) { }
            }
            """
        )
        assertEquals(KotlinArg(0, "lambda", lambda = 1, params = listOf("x")), p.site("a").args[0])
        assertEquals(KotlinArg(0, "lambda", lambda = 2, params = listOf("y", "z")), p.site("b").args[0])
        // nested lambda: document order (pre-order) within the named function
        assertEquals(KotlinArg(1, "lambda", lambda = 3, params = emptyList()), p.site("c").args[1])
        assertEquals(KotlinArg(1, "lambda", lambda = 4, params = emptyList()), p.site("d").args[1])
    }

    @Test
    fun `lambda outside a named function has no ordinal`() {
        val p = Fixture.parse(
            """
            val routes = router { r -> r }
            """
        )
        assertEquals(KotlinArg(0, "lambda", lambda = null, params = listOf("r")), p.site("router").args[0])
    }

    @Test
    fun `call arguments carry callee name position and receiver`() {
        val (p, a) = args("f(g(1), svc.load(2), Thing())")
        assertEquals(KotlinArg(0, "call", name = "g", pos = p.pos("g(1)")), a[0])
        assertEquals(KotlinArg(1, "call", name = "load", receiver = "svc", pos = p.pos("load(")), a[1])
        assertEquals(KotlinArg(2, "call", name = "Thing", pos = p.pos("Thing(")), a[2])
    }

    @Test
    fun `other expressions keep their text`() {
        val (_, a) = args("f(a.b, 1 + 2, -1, list[0])")
        assertEquals(KotlinArg(0, "other", value = "a.b"), a[0])
        assertEquals(KotlinArg(1, "other", value = "1 + 2"), a[1])
        assertEquals(KotlinArg(2, "other", value = "-1"), a[2])
        assertEquals(KotlinArg(3, "other", value = "list[0]"), a[3])
    }

    @Test
    fun `named arguments keep their name and trailing lambda follows value args`() {
        val (_, a) = args("f(\"/x\", method = GET, produces = \"json\") { }")
        assertEquals(KotlinArg(0, "string", value = "/x"), a[0])
        assertEquals(KotlinArg(1, "name", name = "GET", arg_name = "method"), a[1])
        assertEquals(KotlinArg(2, "string", value = "json", arg_name = "produces"), a[2])
        assertEquals("lambda", a[3].kind)
        assertEquals(3, a[3].index)
        assertNull(a[3].arg_name)
    }
}
