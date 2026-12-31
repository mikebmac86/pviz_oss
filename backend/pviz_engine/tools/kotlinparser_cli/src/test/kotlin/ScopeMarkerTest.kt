// SPDX-License-Identifier: AGPL-3.0-only
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** refs_call receiver / implicit-receiver evidence and the scope markers the Python resolver walks. */
class ScopeMarkerTest {

    @Test
    fun `labeled this records the label as receiver_name`() {
        val p = Fixture.parse(
            """
            package p

            class Outer {
                inner class In {
                    fun f() {
                        this@Outer.go()
                        this.stay()
                    }
                }
            }
            """
        )
        val go = p.ref("go")
        assertEquals("qualified_call", go.source_kind)
        assertFalse(go.is_unqualified_direct_call)
        assertEquals("this", go.receiver_kind)
        assertEquals("Outer", go.receiver_name)
        assertNull(go.receiver_type)
        assertEquals("this", p.ref("stay").receiver_kind)
        assertNull(p.ref("stay").receiver_name)
        assertEquals("this_class", p.ref("stay").receiver_type_source)
        assertEquals("p.Outer.In.f", go.caller_function_fq)
    }

    @Test
    fun `enum entry body emits an enum_entry barrier`() {
        val p = Fixture.parse(
            """
            package p

            enum class E(val x: Int) {
                A(seed(1)) {
                    override fun f() = helper()
                },
                B(2);

                open fun f() = 0
            }
            """
        )
        val helper = p.ref("helper")
        assertEquals(listOf("enum_entry:p.E.A"), helper.implicit_receiver_barriers)
        assertEquals("p.E.A.f", helper.caller_function_fq)
        assertEquals("p.E.A", helper.caller_class_fq)
        assertNull(helper.implicit_receiver_source)

        // enum entry constructor arguments: static `<clinit>` caller, no barrier
        val seed = p.ref("seed")
        assertEquals(emptyList(), seed.implicit_receiver_barriers)
        assertEquals("p.E.<clinit>", seed.caller_function_fq)
        assertEquals("p.E", seed.caller_static_scope_fq)
        assertNull(seed.caller_class_fq)
    }

    @Test
    fun `local class body emits a local_class barrier with its canonical id`() {
        val p = Fixture.parse(
            """
            package p

            fun outer() {
                class L : Base() {
                    val v = 1
                    fun m() { helper() }
                }
                L().m()
                val l = L()
                l.m()
            }
            """
        )
        val helper = p.ref("helper")
        assertEquals(listOf("local_class:p.outer.L"), helper.implicit_receiver_barriers)
        assertEquals("p.outer.L.m", helper.caller_function_fq)
        assertEquals("p.outer.L", helper.caller_class_fq)
        // the enclosing function is top level: no named class supplies an implicit receiver
        assertNull(helper.implicit_receiver_source)

        val local = p.file.local_classifiers.single()
        assertEquals("p.outer.L", local.id)
        assertEquals("class", local.kind)
        assertEquals("L", local.name)
        assertEquals(listOf("Base"), local.super_types)
        assertEquals(listOf("m", "v"), local.member_names)
        assertEquals(listOf("p.outer.L.m"), local.member_functions.map { it.fq_name })
        assertNull(local.context_class_fq)

        // `L().m()` and `val l = L(); l.m()` both name the local class
        val ms = p.refs("m")
        assertEquals(2, ms.size)
        assertTrue(ms.all { it.receiver_local_classifier == "p.outer.L" }, ms.toString())
    }

    @Test
    fun `object literal emits an anonymous_object barrier`() {
        val p = Fixture.parse(
            """
            package p

            class C {
                fun f() {
                    val r = object : Runnable {
                        override fun run() { helper() }
                    }
                }
            }
            """
        )
        val helper = p.ref("helper")
        assertEquals(listOf("anonymous_object:p.C.f.r.<anonymous#1>"), helper.implicit_receiver_barriers)
        assertEquals("p.C.f.r.<anonymous#1>.run", helper.caller_function_fq)
        assertEquals("p.C", helper.caller_class_fq)
        val literal = p.file.local_classifiers.single()
        assertEquals("anonymous_object", literal.kind)
        assertNull(literal.name)
        assertEquals(listOf("Runnable"), literal.super_types)
        assertEquals("p.C", literal.context_class_fq)
    }

    @Test
    fun `lambda barriers name the host call, its line and the argument slot`() {
        val p = Fixture.parse(
            """
            class C {
                fun f(x: X) {
                    run { a() }
                    x.apply { b() }
                    with(x, { c() })
                    build(block = { d() })
                }
            }
            """
        )
        fun check(name: String, barrier: String, slot: String) {
            val r = p.ref(name)
            assertEquals(listOf(barrier), r.implicit_receiver_barriers, name)
            assertEquals(listOf(p.line("$name()")), r.implicit_receiver_barrier_lines, name)
            assertEquals(listOf(slot), r.implicit_receiver_barrier_args, name)
            assertEquals("this_class_nested", r.implicit_receiver_source, name)
        }
        check("a", "lambda:run", "t")
        check("b", "lambda:.apply", "t")
        check("c", "lambda:with", "1")
        check("d", "lambda:build", "n:block")
    }

    @Test
    fun `extension function barrier and direct member implicit receiver`() {
        val p = Fixture.parse(
            """
            class C {
                fun direct() { a() }
                fun String.ext() { b() }
            }
            """
        )
        assertEquals("this_class", p.ref("a").implicit_receiver_source)
        assertEquals(emptyList(), p.ref("a").implicit_receiver_barriers)
        assertEquals(listOf("extension_function:String"), p.ref("b").implicit_receiver_barriers)
        assertEquals("String", p.ref("b").caller_receiver_type)
        assertEquals("C.String.ext", p.ref("b").caller_function_fq)
    }

    @Test
    fun `constructor default value has a static init caller`() {
        val p = Fixture.parse(
            """
            package p

            class C(val x: Int = compute(1))
            """
        )
        val compute = p.ref("compute")
        assertEquals("p.C.<init>", compute.caller_function_fq)
        assertEquals("p.C", compute.caller_static_scope_fq)
        assertNull(compute.caller_class_fq)
    }
}
