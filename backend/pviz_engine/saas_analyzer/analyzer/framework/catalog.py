# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/catalog.py
"""
Framework detection catalog (FW-02, pass F01).

One row per framework of the charter universe (FRAMEWORK_SUPPORT_MATRIX.json,
82 rows) plus the out-of-charter reference adapters (Rails, Flask, FastAPI,
Starlette, Django, Celery, pytest). A row is data only:

  key           stable framework id used in every framework fact
  name          display name (the support-matrix name)
  family        support-matrix family
  languages     fact languages whose source can carry the import evidence
  ecosystem     manifest ecosystem: go | npm | cargo | maven | gem | pypi
  packages      manifest coordinates. go/npm/cargo/gem/pypi: package names;
                a trailing "/" is a scope prefix ("@remix-run/"). maven:
                "group:artifact" with a trailing "*" artifact prefix
                ("io.ktor:*"), or "plugin:<gradle plugin id>"
  imports       import evidence prefixes, matched on a path/segment
                boundary only (never a substring): go import paths, JVM
                packages ("org.springframework.web"), npm specifiers, Rust
                crate idents, Ruby require paths, Python top-level modules
  import_exclude  prefixes that must NOT count (Hilt is not plain Dagger)
  stdlib        True: the toolchain provides the package; an import inside
                a module scope is EXACT without a manifest dependency
  charter       False for the reference adapters outside the charter

Matching is exact coordinate / boundary-prefix matching; an in-repo package
that merely shares a framework's leaf name (`example.com/app/internal/gin`,
`@acme/not-react`) never matches.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple

GO = ("go",)
JVM = ("java", "kotlin")
KT = ("kotlin",)
TS = ("typescript_javascript",)
RS = ("rust",)
RB = ("ruby",)
PY = ("python",)


@dataclass(frozen=True)
class FrameworkSpec:
    key: str
    name: str
    family: str
    languages: Tuple[str, ...]
    ecosystem: str
    packages: Tuple[str, ...]
    imports: Tuple[str, ...]
    import_exclude: Tuple[str, ...] = field(default_factory=tuple)
    stdlib: bool = False
    charter: bool = True


def _f(key, name, family, languages, ecosystem, packages, imports, **kw) -> FrameworkSpec:
    return FrameworkSpec(key, name, family, tuple(languages), ecosystem, tuple(packages), tuple(imports), **kw)


FRAMEWORKS: Tuple[FrameworkSpec, ...] = (
    # ---------------------------------------------------------------- Go (15)
    _f("net_http", "net/http", "go.http_router", GO, "go", (), ("net/http",), stdlib=True),
    _f("gin", "Gin", "go.http_router", GO, "go", ("github.com/gin-gonic/gin",), ("github.com/gin-gonic/gin",)),
    _f("echo", "Echo", "go.http_router", GO, "go", ("github.com/labstack/echo",), ("github.com/labstack/echo",)),
    _f("chi", "Chi", "go.http_router", GO, "go", ("github.com/go-chi/chi",), ("github.com/go-chi/chi",)),
    _f("fiber", "Fiber", "go.http_router", GO, "go", ("github.com/gofiber/fiber",), ("github.com/gofiber/fiber",)),
    _f("gorilla_mux", "Gorilla/mux", "go.http_router", GO, "go", ("github.com/gorilla/mux",), ("github.com/gorilla/mux",)),
    _f("grpc_go", "gRPC-Go", "go.rpc_services", GO, "go", ("google.golang.org/grpc",), ("google.golang.org/grpc",)),
    _f("gorm", "GORM", "go.orm", GO, "go", ("gorm.io/gorm", "github.com/jinzhu/gorm"), ("gorm.io/gorm", "github.com/jinzhu/gorm")),
    _f("fx", "Fx", "go.di_codegen", GO, "go", ("go.uber.org/fx",), ("go.uber.org/fx",)),
    _f("wire", "Wire", "go.di_codegen", GO, "go", ("github.com/google/wire",), ("github.com/google/wire",)),
    _f("cobra", "Cobra", "go.cli", GO, "go", ("github.com/spf13/cobra",), ("github.com/spf13/cobra",)),
    _f("go_zero", "go-zero", "go.rpc_services", GO, "go", ("github.com/zeromicro/go-zero",), ("github.com/zeromicro/go-zero",)),
    _f("kratos", "Kratos", "go.rpc_services", GO, "go", ("github.com/go-kratos/kratos",), ("github.com/go-kratos/kratos",)),
    _f("go_kit", "go-kit", "go.rpc_services", GO, "go", ("github.com/go-kit/kit",), ("github.com/go-kit/kit",)),
    _f("beego", "Beego", "go.http_router", GO, "go", ("github.com/beego/beego", "github.com/astaxie/beego"),
       ("github.com/beego/beego", "github.com/astaxie/beego")),
    # --------------------------------------------------------------- JVM (22)
    _f("spring_core", "Spring Boot / Core / DI", "jvm.di_container", JVM, "maven",
       ("org.springframework.boot:*", "org.springframework:spring-context", "org.springframework:spring-core",
        "org.springframework:spring-beans", "plugin:org.springframework.boot"),
       ("org.springframework.boot", "org.springframework.context", "org.springframework.stereotype",
        "org.springframework.beans")),
    _f("spring_web", "Spring MVC / WebFlux", "jvm.annotated_web", JVM, "maven",
       ("org.springframework:spring-webmvc", "org.springframework:spring-webflux", "org.springframework:spring-web",
        "org.springframework.boot:spring-boot-starter-web", "org.springframework.boot:spring-boot-starter-webflux"),
       ("org.springframework.web",)),
    _f("spring_data", "Spring Data / JPA", "jvm.persistence", JVM, "maven",
       ("org.springframework.data:*", "org.springframework.boot:spring-boot-starter-data-*"),
       ("org.springframework.data",)),
    _f("spring_security", "Spring Security", "jvm.security_middleware", JVM, "maven",
       ("org.springframework.security:*", "org.springframework.boot:spring-boot-starter-security"),
       ("org.springframework.security",)),
    _f("spring_events", "Spring Events / Scheduling", "jvm.events_scheduling", JVM, "maven",
       ("org.springframework:spring-context", "org.springframework.boot:*"),
       ("org.springframework.scheduling", "org.springframework.context.event", "org.springframework.transaction.event")),
    _f("jakarta_cdi", "Jakarta CDI", "jvm.di_container", JVM, "maven",
       ("jakarta.enterprise:*", "jakarta.inject:*", "javax.inject:*", "javax.enterprise:*"),
       ("jakarta.inject", "jakarta.enterprise", "javax.inject", "javax.enterprise")),
    _f("jax_rs", "JAX-RS", "jvm.annotated_web", JVM, "maven",
       ("jakarta.ws.rs:*", "javax.ws.rs:*", "org.glassfish.jersey.core:*", "org.glassfish.jersey.containers:*"),
       ("jakarta.ws.rs", "javax.ws.rs")),
    _f("servlet", "Servlet", "jvm.annotated_web", JVM, "maven",
       ("jakarta.servlet:*", "javax.servlet:*"), ("jakarta.servlet", "javax.servlet")),
    _f("jakarta_persistence", "Jakarta Persistence", "jvm.persistence", JVM, "maven",
       ("jakarta.persistence:*", "javax.persistence:*"), ("jakarta.persistence", "javax.persistence")),
    _f("hibernate", "Hibernate", "jvm.persistence", JVM, "maven",
       ("org.hibernate:*", "org.hibernate.orm:*"), ("org.hibernate",)),
    _f("quarkus", "Quarkus", "jvm.di_container", JVM, "maven", ("io.quarkus:*", "plugin:io.quarkus"), ("io.quarkus",)),
    _f("micronaut", "Micronaut", "jvm.di_container", JVM, "maven",
       ("io.micronaut:*", "io.micronaut.*:*", "plugin:io.micronaut.application"), ("io.micronaut",)),
    _f("ktor", "Ktor", "jvm.dsl_web", KT, "maven", ("io.ktor:*", "plugin:io.ktor.plugin"), ("io.ktor",)),
    _f("vertx", "Vert.x", "jvm.dsl_web", JVM, "maven", ("io.vertx:*",), ("io.vertx",)),
    _f("dropwizard", "Dropwizard", "jvm.annotated_web", JVM, "maven", ("io.dropwizard:*",), ("io.dropwizard",)),
    _f("dagger", "Dagger", "jvm.di_container", JVM, "maven", ("com.google.dagger:dagger*",), ("dagger",),
       import_exclude=("dagger.hilt",)),
    _f("hilt", "Hilt", "jvm.di_container", JVM, "maven",
       ("com.google.dagger:hilt-*", "plugin:com.google.dagger.hilt.android"), ("dagger.hilt",)),
    _f("mybatis", "MyBatis", "jvm.persistence", JVM, "maven", ("org.mybatis:*", "org.mybatis.spring.boot:*"),
       ("org.apache.ibatis", "org.mybatis")),
    _f("android", "Android", "jvm.ui_platform", JVM, "maven",
       ("plugin:com.android.application", "plugin:com.android.library", "androidx.appcompat:*", "androidx.core:*"),
       ("android", "androidx.appcompat", "androidx.activity", "androidx.fragment", "androidx.lifecycle")),
    _f("compose", "Jetpack Compose", "jvm.ui_platform", KT, "maven",
       ("androidx.compose.*:*", "org.jetbrains.compose:*", "plugin:org.jetbrains.compose"), ("androidx.compose",)),
    _f("javafx", "JavaFX", "jvm.ui_platform", JVM, "maven", ("org.openjfx:*", "plugin:org.openjfx.javafxplugin"),
       ("javafx",)),
    _f("junit5", "JUnit 5", "jvm.test", JVM, "maven", ("org.junit.jupiter:*", "org.junit:junit-bom"),
       ("org.junit.jupiter",)),
    # ------------------------------------------------------------- TS/JS (29)
    _f("react", "React", "ts.component_ui", TS, "npm", ("react", "react-dom"), ("react", "react-dom")),
    _f("nextjs", "Next.js", "ts.file_routing_meta", TS, "npm", ("next",), ("next",)),
    _f("angular", "Angular", "ts.decorator_di_web", TS, "npm", ("@angular/core",), ("@angular/",)),
    _f("vue", "Vue", "ts.component_ui", TS, "npm", ("vue",), ("vue",)),
    _f("nuxt", "Nuxt", "ts.file_routing_meta", TS, "npm", ("nuxt",), ("nuxt", "#app", "#imports")),
    _f("svelte", "Svelte / SvelteKit", "ts.file_routing_meta", TS, "npm", ("svelte", "@sveltejs/kit"),
       ("svelte", "@sveltejs/kit", "$app/")),
    _f("express", "Express", "ts.imperative_http", TS, "npm", ("express",), ("express",)),
    _f("nestjs", "NestJS", "ts.decorator_di_web", TS, "npm", ("@nestjs/core", "@nestjs/common"), ("@nestjs/",)),
    _f("fastify", "Fastify", "ts.imperative_http", TS, "npm", ("fastify",), ("fastify",)),
    _f("hono", "Hono", "ts.imperative_http", TS, "npm", ("hono",), ("hono",)),
    _f("astro", "Astro", "ts.file_routing_meta", TS, "npm", ("astro",), ("astro", "astro:")),
    _f("react_router", "React Router / Remix", "ts.file_routing_meta", TS, "npm",
       ("react-router", "react-router-dom", "@remix-run/", "@react-router/"),
       ("react-router", "react-router-dom", "@remix-run/", "@react-router/")),
    _f("trpc", "tRPC", "ts.rpc", TS, "npm", ("@trpc/",), ("@trpc/",)),
    _f("prisma", "Prisma", "ts.orm", TS, "npm", ("prisma", "@prisma/client"), ("@prisma/client",)),
    _f("typeorm", "TypeORM", "ts.orm", TS, "npm", ("typeorm",), ("typeorm",)),
    _f("drizzle", "Drizzle", "ts.orm", TS, "npm", ("drizzle-orm",), ("drizzle-orm",)),
    _f("koa", "Koa", "ts.imperative_http", TS, "npm", ("koa", "@koa/router", "koa-router"),
       ("koa", "@koa/router", "koa-router")),
    _f("elysia", "Elysia", "ts.imperative_http", TS, "npm", ("elysia",), ("elysia",)),
    _f("nitro_h3", "Nitro / h3", "ts.imperative_http", TS, "npm", ("nitropack", "nitro", "h3"),
       ("nitropack", "h3", "#imports")),
    _f("adonisjs", "AdonisJS", "ts.decorator_di_web", TS, "npm", ("@adonisjs/core",), ("@adonisjs/",)),
    _f("strapi", "Strapi", "ts.build_cms", TS, "npm", ("@strapi/strapi",), ("@strapi/",)),
    _f("solid", "Solid / SolidStart", "ts.file_routing_meta", TS, "npm", ("solid-js", "@solidjs/start"),
       ("solid-js", "@solidjs/")),
    _f("lit", "Lit", "ts.component_ui", TS, "npm", ("lit", "lit-element"), ("lit", "lit-element")),
    _f("preact", "Preact", "ts.component_ui", TS, "npm", ("preact",), ("preact",)),
    _f("electron", "Electron", "ts.desktop_crossruntime", TS, "npm", ("electron",), ("electron",)),
    _f("redux_toolkit", "Redux Toolkit", "ts.state_data", TS, "npm", ("@reduxjs/toolkit",), ("@reduxjs/toolkit",)),
    _f("tanstack_router", "TanStack Router", "ts.file_routing_meta", TS, "npm",
       ("@tanstack/react-router", "@tanstack/router", "@tanstack/solid-router"),
       ("@tanstack/react-router", "@tanstack/router", "@tanstack/solid-router")),
    _f("tanstack_query", "TanStack Query", "ts.state_data", TS, "npm",
       ("@tanstack/react-query", "@tanstack/query-core", "@tanstack/vue-query", "@tanstack/svelte-query",
        "@tanstack/solid-query"),
       ("@tanstack/react-query", "@tanstack/query-core", "@tanstack/vue-query", "@tanstack/svelte-query",
        "@tanstack/solid-query")),
    _f("vite", "Vite", "ts.build_cms", TS, "npm", ("vite",), ("vite",)),
    # -------------------------------------------------------------- Rust (16)
    _f("axum", "Axum", "rust.http", RS, "cargo", ("axum",), ("axum",)),
    _f("tower", "Tower", "rust.http", RS, "cargo", ("tower", "tower-http"), ("tower", "tower_http")),
    _f("actix_web", "Actix Web", "rust.http", RS, "cargo", ("actix-web",), ("actix_web",)),
    _f("rocket", "Rocket", "rust.http", RS, "cargo", ("rocket",), ("rocket",)),
    _f("tokio", "Tokio", "rust.runtime", RS, "cargo", ("tokio",), ("tokio",)),
    _f("tonic", "tonic", "rust.rpc", RS, "cargo", ("tonic",), ("tonic",)),
    _f("tauri", "Tauri", "rust.desktop", RS, "cargo", ("tauri",), ("tauri",)),
    _f("diesel", "Diesel", "rust.orm", RS, "cargo", ("diesel",), ("diesel",)),
    _f("sea_orm", "SeaORM", "rust.orm", RS, "cargo", ("sea-orm",), ("sea_orm",)),
    _f("bevy", "Bevy", "rust.ecs", RS, "cargo", ("bevy",), ("bevy",)),
    _f("leptos", "Leptos", "rust.ui_wasm", RS, "cargo", ("leptos",), ("leptos",)),
    _f("dioxus", "Dioxus", "rust.ui_wasm", RS, "cargo", ("dioxus",), ("dioxus",)),
    _f("yew", "Yew", "rust.ui_wasm", RS, "cargo", ("yew",), ("yew",)),
    _f("clap", "clap", "rust.cli", RS, "cargo", ("clap",), ("clap",)),
    _f("warp", "Warp", "rust.http", RS, "cargo", ("warp",), ("warp",)),
    _f("poem", "Poem", "rust.http", RS, "cargo", ("poem", "poem-openapi"), ("poem", "poem_openapi")),
    # ------------------------------------- reference adapters (outside charter)
    _f("rails", "Rails", "ruby.mvc", RB, "gem", ("rails", "railties", "actionpack", "activerecord"),
       ("rails", "action_controller", "active_record", "action_dispatch"), charter=False),
    _f("flask", "Flask", "python.http", PY, "pypi", ("flask",), ("flask",), charter=False),
    _f("fastapi", "FastAPI", "python.http", PY, "pypi", ("fastapi",), ("fastapi",), charter=False),
    _f("starlette", "Starlette", "python.http", PY, "pypi", ("starlette",), ("starlette",), charter=False),
    _f("django", "Django", "python.mvc", PY, "pypi", ("django",), ("django",), charter=False),
    _f("celery", "Celery", "python.tasks", PY, "pypi", ("celery",), ("celery",), charter=False),
    _f("pytest", "pytest", "python.test", PY, "pypi", ("pytest",), ("pytest", "_pytest"), charter=False),
    # gRPC outside Go / Rust (2026-12-02, analyzer/framework/grpc_polyglot.py; C# is detected by its adapter)
    _f("grpc_python", "gRPC Python", "python.rpc", PY, "pypi", ("grpcio",), ("grpc",), charter=False),
    _f("grpc_java", "gRPC Java", "jvm.rpc", ("java",), "maven", ("io.grpc:*",), ("io.grpc",), charter=False),
    _f("grpc_node", "gRPC Node", "ts.rpc", TS, "npm", ("@grpc/grpc-js", "grpc"), ("@grpc/grpc-js", "grpc"),
       charter=False),
)

BY_KEY: Dict[str, FrameworkSpec] = {f.key: f for f in FRAMEWORKS}
CHARTER_FRAMEWORKS: Tuple[FrameworkSpec, ...] = tuple(f for f in FRAMEWORKS if f.charter)


def frameworks_for_language(language: str) -> Tuple[FrameworkSpec, ...]:
    return tuple(f for f in FRAMEWORKS if language in f.languages)


def _boundary_match(spec: str, prefix: str, sep: str) -> bool:
    if prefix.endswith("/") or prefix.endswith(":"):
        return spec.startswith(prefix)
    return spec == prefix or spec.startswith(prefix + sep)


def import_matches(fw: FrameworkSpec, spec: str) -> bool:
    """Exact / boundary-prefix import match (never a substring)."""
    sep = "." if fw.ecosystem == "maven" else ("::" if fw.ecosystem == "cargo" else "/")
    if fw.ecosystem == "pypi":
        sep = "."
    if any(_boundary_match(spec, ex, sep) for ex in fw.import_exclude):
        return False
    return any(_boundary_match(spec, p, sep) for p in fw.imports)


def package_matches(fw: FrameworkSpec, coordinate: str) -> bool:
    """Manifest coordinate match. maven coordinates are `group:artifact` or
    `plugin:<id>`; a trailing `*` matches an artifact (or group) prefix."""
    c = coordinate.strip()
    for p in fw.packages:
        if fw.ecosystem == "maven":
            if p.startswith("plugin:"):
                if c == p:
                    return True
                continue
            if c.startswith("plugin:"):
                continue
            pg, _, pa = p.partition(":")
            cg, _, ca = c.partition(":")
            group_ok = cg == pg or (pg.endswith("*") and cg.startswith(pg[:-1]))
            art_ok = ca == pa or (pa.endswith("*") and ca.startswith(pa[:-1]))
            if group_ok and art_ok:
                return True
        elif fw.ecosystem == "go":
            if c == p or c.startswith(p + "/"):
                return True
        elif p.endswith("/"):
            if c.startswith(p):
                return True
        elif fw.ecosystem == "pypi":
            if c.lower().replace("_", "-") == p:
                return True
        elif c == p:
            return True
    return False
