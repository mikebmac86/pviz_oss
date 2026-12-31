// SPDX-License-Identifier: AGPL-3.0-only
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** KotlinCallSite records (Models.kt FW-08/FW-11 + Phase 7 receiver_decl / receiver_decl_type / receiver_binding). */
class CallSiteTest {

    @Test
    fun `builder chain records both calls and links the receiver call`() {
        val p = Fixture.parse(
            """
            package p

            fun use(web: WebClient) {
                web.get().uri("/x")
            }
            """
        )
        assertOk(p)
        val get = p.site("get")
        assertEquals(p.pos(".get(", delta = 1), get.pos)
        assertTrue(get.qualified)
        assertEquals("simple_name", get.receiver_kind)
        assertEquals("web", get.receiver_name)
        assertEquals(emptyList(), get.args)
        assertNull(get.receiver_pos)
        assertEquals("p.use", get.caller_function_fq)
        assertNull(get.caller_class_fq)
        assertEquals("(WebClient)", get.caller_signature)

        val uri = p.site("uri")
        assertTrue(uri.qualified)
        assertEquals("call", uri.receiver_kind)
        assertNull(uri.receiver_name)
        assertEquals(get.pos, uri.receiver_pos)
        assertEquals(listOf(KotlinArg(0, "string", value = "/x")), uri.args)
        assertNull(uri.receiver_decl)
        assertEquals(listOf("get", "uri"), p.file.call_sites.map { it.name })
    }

    @Test
    fun `direct call receiver gives receiver_kind call`() {
        val p = Fixture.parse(
            """
            fun f() {
                client().send()
            }
            """
        )
        val send = p.site("send")
        assertEquals("call", send.receiver_kind)
        assertEquals(p.pos("client("), send.receiver_pos)
        // `client()` is unqualified and has no arguments: not a call site.
        assertEquals(emptyList(), p.sites("client"))
    }

    @Test
    fun `unqualified call without arguments is not recorded`() {
        val p = Fixture.parse(
            """
            fun f() {
                g()
                h(1)
            }
            """
        )
        assertEquals(listOf("h"), p.file.call_sites.map { it.name })
        val h = p.site("h")
        assertFalse(h.qualified)
        assertEquals("none", h.receiver_kind)
        assertNull(h.receiver_name)
        assertEquals(p.pos("h(1)"), h.pos)
    }

    @Test
    fun `unqualified call with only a trailing lambda is recorded`() {
        val p = Fixture.parse(
            """
            fun f() {
                routing { }
            }
            """
        )
        val routing = p.site("routing")
        assertEquals(1, routing.args.size)
        assertEquals("lambda", routing.args[0].kind)
    }

    @Test
    fun `parameter receiver has parameter_declared_type`() {
        val p = Fixture.parse(
            """
            fun f(c: WebClient?) {
                c.get()
            }
            """
        )
        val get = p.site("get")
        assertEquals("parameter_declared_type", get.receiver_decl)
        assertEquals("WebClient?", get.receiver_decl_type)
        assertNull(get.receiver_binding)
    }

    @Test
    fun `member property with declared type binds its initializer call`() {
        val p = Fixture.parse(
            """
            package p

            class Api {
                private val client: WebClient = WebClient.builder().build()

                fun call() {
                    client.get()
                }
            }
            """
        )
        val get = p.site("get")
        assertEquals("simple_name", get.receiver_kind)
        assertEquals("client", get.receiver_name)
        assertEquals("property_declared_type", get.receiver_decl)
        assertEquals("WebClient", get.receiver_decl_type)
        // initializer is a dot-qualified chain: the binding is its outermost selector call (`build`)
        assertEquals(p.pos("build("), get.receiver_binding)
        assertEquals("p.Api.call", get.caller_function_fq)
        assertEquals("p.Api", get.caller_class_fq)
    }

    @Test
    fun `local val constructor init binds the constructor call`() {
        val p = Fixture.parse(
            """
            fun f() {
                val c = Client("a")
                c.send(1)
            }
            """
        )
        val send = p.site("send")
        assertEquals("local_constructor_init", send.receiver_decl)
        assertEquals("Client", send.receiver_decl_type)
        assertEquals(p.pos("Client("), send.receiver_binding)
    }

    @Test
    fun `local var has a type but no binding`() {
        val p = Fixture.parse(
            """
            fun f() {
                var c = Client("a")
                c.send(1)
            }
            """
        )
        val send = p.site("send")
        assertEquals("local_constructor_init", send.receiver_decl)
        assertEquals("Client", send.receiver_decl_type)
        assertNull(send.receiver_binding)
    }

    @Test
    fun `untyped val from a factory call is untyped with a binding`() {
        val p = Fixture.parse(
            """
            fun f() {
                val web = WebClient.create("http://h")
                web.get().uri("/x")
            }
            """
        )
        val get = p.site("get")
        assertEquals("untyped", get.receiver_decl)
        assertNull(get.receiver_decl_type)
        assertEquals(p.pos("create("), get.receiver_binding)
        // the factory call itself: receiver `WebClient` has no visible binding
        val create = p.site("create")
        assertEquals("simple_name", create.receiver_kind)
        assertEquals("WebClient", create.receiver_name)
        assertNull(create.receiver_decl)
        assertNull(create.receiver_decl_type)
        assertNull(create.receiver_binding)
    }

    @Test
    fun `local declared type binds an unqualified initializer call`() {
        val p = Fixture.parse(
            """
            fun f() {
                val api: Api = make(1)
                api.call()
            }
            """
        )
        val call = p.site("call")
        assertEquals("local_declared_type", call.receiver_decl)
        assertEquals("Api", call.receiver_decl_type)
        assertEquals(p.pos("make("), call.receiver_binding)
    }

    @Test
    fun `local literal init has the literal type and no binding`() {
        val p = Fixture.parse(
            """
            fun f() {
                val s = "abc"
                s.trim()
            }
            """
        )
        val trim = p.site("trim")
        assertEquals("local_literal_init", trim.receiver_decl)
        assertEquals("String", trim.receiver_decl_type)
        assertNull(trim.receiver_binding)
    }

    @Test
    fun `top-level val is a property binding`() {
        val p = Fixture.parse(
            """
            package p

            val client = Client()

            fun f() {
                client.send()
            }
            """
        )
        val send = p.site("send")
        assertEquals("property_constructor_init", send.receiver_decl)
        assertEquals("Client", send.receiver_decl_type)
        assertEquals(p.pos("Client("), send.receiver_binding)
    }

    @Test
    fun `object and class names have no binding`() {
        val p = Fixture.parse(
            """
            object Registry {
                fun add(x: Int) {}
            }

            fun f() {
                Registry.add(1)
                Unknown.call()
            }
            """
        )
        for (name in listOf("add", "call")) {
            val s = p.site(name)
            assertEquals("simple_name", s.receiver_kind)
            assertNull(s.receiver_decl, name)
            assertNull(s.receiver_decl_type, name)
            assertNull(s.receiver_binding, name)
        }
        assertEquals("Registry", p.site("add").receiver_name)
    }

    @Test
    fun `lambda parameters and implicit it are untyped bindings`() {
        val p = Fixture.parse(
            """
            fun f(items: List<Item>) {
                items.forEach { item -> item.run() }
                items.forEach { it.stop() }
                items.map { x: Item -> x.go() }
            }
            """
        )
        assertEquals("untyped", p.site("run").receiver_decl)
        assertEquals("untyped", p.site("stop").receiver_decl)
        assertNull(p.site("stop").receiver_decl_type)
        assertEquals("parameter_declared_type", p.site("go").receiver_decl)
        assertEquals("Item", p.site("go").receiver_decl_type)
        assertEquals("parameter_declared_type", p.sites("forEach")[0].receiver_decl)
        assertEquals("List<Item>", p.sites("forEach")[0].receiver_decl_type)
    }

    @Test
    fun `nearest binding wins over an outer one`() {
        val p = Fixture.parse(
            """
            val c = Outer()

            fun f(c: Param) {
                run {
                    val c = Inner()
                    c.go()
                }
                c.stop()
            }
            """
        )
        assertEquals("local_constructor_init", p.site("go").receiver_decl)
        assertEquals("Inner", p.site("go").receiver_decl_type)
        assertEquals("parameter_declared_type", p.site("stop").receiver_decl)
        assertEquals("Param", p.site("stop").receiver_decl_type)
    }

    @Test
    fun `constructor val parameter and destructuring entries are bindings without an initializer`() {
        val p = Fixture.parse(
            """
            class C(private val api: Api) {
                fun f() {
                    api.go()
                    val (a, b) = pair(1)
                    a.stop()
                }
            }
            """
        )
        val go = p.site("go")
        assertEquals("property_declared_type", go.receiver_decl)
        assertEquals("Api", go.receiver_decl_type)
        assertNull(go.receiver_binding)
        assertEquals("untyped", p.site("stop").receiver_decl)
        assertNull(p.site("stop").receiver_binding)
    }

    @Test
    fun `a val declared after the call is not visible`() {
        val p = Fixture.parse(
            """
            fun f() {
                x.go()
                val x = Thing()
            }
            """
        )
        assertNull(p.site("go").receiver_decl)
    }

    @Test
    fun `this and labeled this receivers`() {
        val p = Fixture.parse(
            """
            class Outer {
                inner class In {
                    fun f() {
                        this.send(1)
                        this@Outer.go()
                    }
                }
            }
            """
        )
        val send = p.site("send")
        assertEquals("this", send.receiver_kind)
        assertNull(send.receiver_name)
        val go = p.site("go")
        assertEquals("this", go.receiver_kind)
        assertEquals("Outer", go.receiver_name)
        assertEquals("Outer.In.f", go.caller_function_fq)
        assertEquals("Outer.In", go.caller_class_fq)
    }

    @Test
    fun `safe call is qualified`() {
        val p = Fixture.parse(
            """
            fun f(a: A?) {
                a?.b(1)
            }
            """
        )
        val b = p.site("b")
        assertTrue(b.qualified)
        assertEquals("simple_name", b.receiver_kind)
        assertEquals("a", b.receiver_name)
        assertEquals("parameter_declared_type", b.receiver_decl)
    }

    @Test
    fun `a safe-call chain keeps the receiver call's position`() {
        // `a?.b()` is a KtSafeQualifiedExpression: it was "other" with no receiver_pos, so the chain was cut
        val p = Fixture.parse(
            """
            fun f(a: A?) {
                a?.b()?.c(1)
            }
            """
        )
        val c = p.site("c")
        assertEquals("call", c.receiver_kind)
        assertEquals(p.pos(".b(", delta = 1), c.receiver_pos)
    }

    @Test
    fun `a super receiver is super`() {
        // was "other"
        val p = Fixture.parse(
            """
            open class Base { open fun m(x: Int) = x }
            class Sub : Base() {
                override fun m(x: Int) = super.m(x)
            }
            """
        )
        assertEquals("super", p.site("m").receiver_kind)
    }

    @Test
    fun `a top-level val is visible in a class without supertypes`() {
        // it had no binding inside any class, like a type name
        val p = Fixture.parse(
            """
            val client: WebClient = WebClient.create("http://h")

            class Api {
                fun call() = client.get(1)
            }

            class Sub : Base() {
                fun call() = client.put(2)
            }
            """
        )
        val get = p.site("get")
        assertEquals("property_declared_type", get.receiver_decl)
        assertEquals("WebClient", get.receiver_decl_type)
        assertEquals(p.pos("create("), get.receiver_binding)
        // with a supertype the name may be an inherited member the parser cannot see: still no binding
        assertNull(p.site("put").receiver_decl)
    }

    @Test
    fun `a val is not its own initializer's receiver`() {
        // inside `val web = web.get()` the name is still the parameter; the binding used to be the call itself
        val p = Fixture.parse(
            """
            fun f(web: WebClient) {
                val web = web.get()
                web.uri("/x")
            }
            """
        )
        val get = p.site("get")
        assertEquals("parameter_declared_type", get.receiver_decl)
        assertEquals("WebClient", get.receiver_decl_type)
        assertNull(get.receiver_binding)
        // after the declaration the local val is visible: `web.uri` is bound to its initializer call
        assertEquals(p.pos("get("), p.site("uri").receiver_binding)
    }

    @Test
    fun `property access receiver is other`() {
        val p = Fixture.parse(
            """
            fun f() {
                a.b.c(1)
                list[0].d(2)
            }
            """
        )
        assertEquals("other", p.site("c").receiver_kind)
        assertNull(p.site("c").receiver_pos)
        assertEquals("other", p.site("d").receiver_kind)
    }

    @Test
    fun `lambda_host is the innermost host call`() {
        val p = Fixture.parse(
            """
            fun Application.module() {
                routing {
                    route("/api") {
                        get("/x") { call.respond(1) }
                    }
                }
            }
            """
        )
        assertNull(p.site("routing").lambda_host)
        assertEquals(p.pos("routing"), p.site("route").lambda_host)
        assertEquals(p.pos("route("), p.site("get").lambda_host)
        assertEquals(p.pos("get("), p.site("respond").lambda_host)
        assertEquals("Application.module", p.site("get").caller_function_fq)
        assertEquals("Application", p.site("get").caller_receiver_type)
        assertEquals("()", p.site("get").caller_signature)
    }

    @Test
    fun `lambda_host stops at a local function`() {
        val p = Fixture.parse(
            """
            fun f() {
                run {
                    fun inner() { g(1) }
                }
            }
            """
        )
        assertNull(p.site("g").lambda_host)
        assertEquals("f.inner", p.site("g").caller_function_fq)
    }

    @Test
    fun `shadowed marks same-file and local declarations for unqualified calls only`() {
        val p = Fixture.parse(
            """
            fun g(x: Int) {}

            fun f(h: (Int) -> Unit) {
                g(1)
                h(2)
                listOf(3)
                x.g(4)
                val k = { y: Int -> }
                k(5)
            }
            """
        )
        assertTrue(p.siteAt("g(1)").shadowed)
        assertTrue(p.siteAt("h(2)").shadowed)
        assertFalse(p.siteAt("listOf(3)").shadowed)
        assertFalse(p.siteAt("g(4)").shadowed)
        assertTrue(p.siteAt("k(5)").shadowed)
    }

    @Test
    fun `at most six arguments are recorded`() {
        val p = Fixture.parse(
            """
            fun f() {
                many(1, 2, 3, 4, 5, 6, 7, 8)
            }
            """
        )
        assertEquals((0..5).toList(), p.site("many").args.map { it.index })
    }

    @Test
    fun `call sites are sorted by position and callers outside functions use initializer identities`() {
        val p = Fixture.parse(
            """
            package p

            val top = build(1)

            class C {
                val m = make(2)
                init { setup(3) }
            }
            """
        )
        assertEquals(listOf("build", "make", "setup"), p.file.call_sites.map { it.name })
        assertEquals("p.<clinit>", p.site("build").caller_function_fq)
        assertNull(p.site("build").caller_class_fq)
        assertEquals("p.C.<init>", p.site("make").caller_function_fq)
        assertEquals("p.C", p.site("make").caller_class_fq)
        assertEquals("p.C.<init>", p.site("setup").caller_function_fq)
        assertNull(p.site("setup").caller_signature)
    }
}
