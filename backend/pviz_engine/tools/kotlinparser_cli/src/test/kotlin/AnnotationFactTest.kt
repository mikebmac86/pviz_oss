// SPDX-License-Identifier: AGPL-3.0-only
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** FW-10 per-declaration annotation facts (KotlinPsiBasics.kt collectAnnotationFacts). */
class AnnotationFactTest {

    private val controller = """
        package p

        import org.springframework.web.bind.annotation.GetMapping
        import org.springframework.web.bind.annotation.RestController as RC
        import org.springframework.web.bind.annotation.*

        @RC
        @RequestMapping("/api", "/v1")
        class Ctl @Inject constructor(@Value("x") private val a: String) {
            @GetMapping("/a", produces = ["json"])
            fun get(@PathVariable("id") id: String, other: Int, @RequestParam(name = "q") q: String) {}

            @field:Autowired
            lateinit var svc: Svc

            @Inject
            constructor(@Named("n") n: Int) : this("")
        }

        @com.acme.Marker(Ctl::class)
        fun top() {
            @Local val x = 1
        }
    """

    @Test
    fun `type fact with aliased import fq and positional members`() {
        val p = Fixture.parse(controller)
        assertTrue(p.file.ok)
        assertEquals("ok", p.file.parse_status)       // the fixture's secondary constructor no longer makes it "warn"
        val type = p.fact("type", "Ctl")
        assertEquals("p.Ctl", type.owner_fq)
        assertNull(type.param_index)
        assertEquals(p.line("@RC"), type.line)
        assertEquals(listOf("RC", "RequestMapping"), type.annotations.map { it.name })
        val rc = type.annotations[0]
        assertEquals("org.springframework.web.bind.annotation.RestController", rc.fq)
        assertEquals("import", rc.fq_source)
        assertEquals(emptyMap(), rc.members)
        val mapping = type.annotations[1]
        // a wildcard import never proves an fq
        assertNull(mapping.fq)
        assertNull(mapping.fq_source)
        assertEquals(
            mapOf(
                "value" to KotlinArg(0, "string", value = "/api"),
                "value#1" to KotlinArg(0, "string", value = "/v1"),
            ),
            mapping.members
        )
    }

    @Test
    fun `primary and secondary constructors and their parameters`() {
        val p = Fixture.parse(controller)
        val ctors = p.facts("constructor", "<init>")
        assertEquals(2, ctors.size)
        assertEquals(listOf("p.Ctl", "p.Ctl"), ctors.map { it.owner_fq })
        assertEquals(listOf(listOf("Inject"), listOf("Inject")), ctors.map { f -> f.annotations.map { it.name } })

        val params = p.facts("parameter", "<init>").sortedBy { it.line }
        assertEquals(2, params.size)
        assertEquals(0, params[0].param_index)
        assertEquals("p.Ctl", params[0].owner_fq)
        assertEquals("Value", params[0].annotations.single().name)
        assertEquals(mapOf("value" to KotlinArg(0, "string", value = "x")), params[0].annotations.single().members)
        assertEquals(0, params[1].param_index)
        assertEquals("Named", params[1].annotations.single().name)
    }

    @Test
    fun `function fact has the member fq as name, owner, explicit import fq and named members`() {
        val p = Fixture.parse(controller)
        val fn = p.fact("function", "p.Ctl.get")
        assertEquals("p.Ctl", fn.owner_fq)
        val use = fn.annotations.single()
        assertEquals("GetMapping", use.name)
        assertEquals("org.springframework.web.bind.annotation.GetMapping", use.fq)
        assertEquals("import", use.fq_source)
        assertEquals(KotlinArg(0, "string", value = "/a"), use.members["value"])
        assertEquals(KotlinArg(0, "array", value = "[\"json\"]"), use.members["produces"])
        assertEquals(listOf("value", "produces"), use.members.keys.toList())
    }

    @Test
    fun `parameter facts keep the parameter index and skip unannotated parameters`() {
        val p = Fixture.parse(controller)
        val params = p.facts("parameter", "p.Ctl.get")
        assertEquals(listOf(0, 2), params.map { it.param_index })
        assertEquals(mapOf("value" to KotlinArg(0, "string", value = "id")), params[0].annotations.single().members)
        assertEquals(mapOf("name" to KotlinArg(0, "string", value = "q")), params[1].annotations.single().members)
        assertEquals("p.Ctl", params[1].owner_fq)
    }

    @Test
    fun `property fact uses the annotation name without the use-site target`() {
        val p = Fixture.parse(controller)
        val prop = p.fact("property", "p.Ctl.svc")
        assertEquals("p.Ctl", prop.owner_fq)
        assertEquals(listOf("Autowired"), prop.annotations.map { it.name })
    }

    @Test
    fun `constant members keep their kind`() {
        // every constant used to be "number": a boolean, null or char member was read as a numeric value
        val p = Fixture.parse(
            """
            package p

            @Tag(enabled = true, missing = null, sep = ';', order = 3, ratio = 0.5)
            fun f() {}
            """
        )
        val members = p.fact("function", "p.f").annotations.single().members
        assertEquals(
            mapOf("enabled" to "bool", "missing" to "null", "sep" to "char", "order" to "number", "ratio" to "number"),
            members.mapValues { it.value.kind }
        )
    }

    @Test
    fun `qualified annotation and class literal member, local properties skipped`() {
        val p = Fixture.parse(controller)
        val top = p.fact("function", "p.top")
        assertNull(top.owner_fq)
        val marker = top.annotations.single()
        assertEquals("com.acme.Marker", marker.name)
        assertEquals("com.acme.Marker", marker.fq)
        assertEquals("qualified", marker.fq_source)
        assertEquals(mapOf("value" to KotlinArg(0, "class", value = "Ctl")), marker.members)
        // `@Local val x` is a local property: no fact
        assertEquals(emptyList(), p.file.annotation_facts.filter { f -> f.annotations.any { it.name == "Local" } })
    }

    @Test
    fun `facts follow document order and unannotated declarations produce none`() {
        val p = Fixture.parse(
            """
            package p

            class Plain(val a: Int) {
                fun f(x: Int) {}
                val y = 1
            }
            object O
            """
        )
        assertEquals(emptyList(), p.file.annotation_facts)
        val q = Fixture.parse(controller)
        assertEquals(
            listOf("type", "constructor", "parameter", "function", "parameter", "parameter", "property", "constructor", "parameter", "function"),
            q.file.annotation_facts.map { it.target_kind }
        )
    }
}
