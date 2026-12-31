# SPDX-License-Identifier: AGPL-3.0-only
"""Servlet filters of one module ordered by two different things (REMEDIATION_PLAN, open framework gaps: "`@Order`
values and web.xml positions on one precedence scale").

    web.xml                   <filter-mapping> access /*        -> precedence 1 (document position)
    TraceFilter.java          @Component @Order(5)              -> precedence 5
    TenantFilter.java         @Component @Order(7)              -> precedence 7

Both kinds land in the module's one servlet-filter scope. The ordering engine sorted all three by the number and
called the result EXACT (access 1, trace 2, tenant 3), but a document position and an `@Order` value are not
comparable: where the container puts the Spring filters relative to the web.xml mappings depends on how they are
registered, which the source does not show. Now each precedence names its scale, and a scope that mixes scales has
no EXACT order index. A module with one scale keeps its exact order (`test_fw32`).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

D = "src/main/java/app/"
WEB_XML = "src/main/webapp/WEB-INF/web.xml"


def _filter_bean(name, order):
    return (f"package app;\n\nimport org.springframework.core.annotation.Order;\n"
            "import org.springframework.stereotype.Component;\n"
            "import org.springframework.web.filter.OncePerRequestFilter;\n\n"
            f"@Component\n@Order({order})\npublic class {name} extends OncePerRequestFilter {{\n"
            "    @Override\n    protected void doFilterInternal(jakarta.servlet.http.HttpServletRequest request,\n"
            "            jakarta.servlet.http.HttpServletResponse response, jakarta.servlet.FilterChain chain) {\n"
            "    }\n}\n")


FILES = {
    "build.gradle":
        "plugins {\n    id 'java'\n    id 'war'\n    id 'org.springframework.boot' version '3.2.0'\n}\n\n"
        "dependencies {\n"
        "    implementation 'org.springframework.boot:spring-boot-starter-web:3.2.0'\n"
        "    implementation 'jakarta.servlet:jakarta.servlet-api:6.0.0'\n"
        "}\n",
    D + "TraceFilter.java": _filter_bean("TraceFilter", 5),
    D + "TenantFilter.java": _filter_bean("TenantFilter", 7),
    D + "AccessFilter.java":
        "package app;\n\nimport jakarta.servlet.Filter;\nimport jakarta.servlet.FilterChain;\n"
        "import jakarta.servlet.ServletRequest;\nimport jakarta.servlet.ServletResponse;\n\n"
        "public class AccessFilter implements Filter {\n"
        "    @Override\n    public void doFilter(ServletRequest request, ServletResponse response, FilterChain chain) {\n"
        "    }\n}\n",
    D + "PublicController.java":
        "package app;\n\nimport org.springframework.web.bind.annotation.GetMapping;\n"
        "import org.springframework.web.bind.annotation.RestController;\n\n"
        "@RestController\npublic class PublicController {\n"
        "    @GetMapping(\"/health\")\n    public String health() {\n        return \"ok\";\n    }\n}\n",
    WEB_XML:
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<web-app xmlns=\"https://jakarta.ee/xml/ns/jakartaee\" version=\"6.0\">\n"
        "  <filter>\n    <filter-name>access</filter-name>\n    <filter-class>app.AccessFilter</filter-class>\n"
        "  </filter>\n"
        "  <filter-mapping>\n    <filter-name>access</filter-name>\n    <url-pattern>/*</url-pattern>\n"
        "  </filter-mapping>\n"
        "</web-app>\n",
}


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw38")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw38-filter-precedence-scales")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    return bundle["framework"]


def _sym(name, member=None):
    return f"{D}{name}.java#app.{name}" + (f".{member}" if member else "")


def _filters(fw):
    return {r["target"]["symbol"]: r for r in fw["population"]["registrations"]
            if r["kind"] == "MIDDLEWARE" and r["attributes"]["middleware"]["phase"] == "servlet_filter"}


def test_web_xml_positions_and_order_values_share_the_scope(fw):
    filters = _filters(fw)
    assert set(filters) == {_sym("AccessFilter"), _sym("TraceFilter"), _sym("TenantFilter")}
    assert {r["attributes"]["middleware"]["scope"] for r in filters.values()} == {"global:servlet:."}
    assert [filters[_sym(n)]["attributes"]["middleware"]["precedence"]
            for n in ("AccessFilter", "TraceFilter", "TenantFilter")] == [1, 5, 7]


def test_no_order_is_exact_across_two_precedence_scales(fw):
    assert {s: r["order_status"] for s, r in _filters(fw).items()} == {
        _sym("AccessFilter"): "UNRESOLVED", _sym("TraceFilter"): "UNRESOLVED", _sym("TenantFilter"): "UNRESOLVED"}
    health = [r for r in fw["population"]["registrations"]
              if r["kind"] == "ROUTE_HANDLER" and r["target"].get("symbol") == _sym("PublicController", "health")]
    assert len(health) == 1
    chain = health[0]["attributes"]["middleware_chain"]
    assert {c["target"] for c in chain} == {_sym("AccessFilter"), _sym("TraceFilter"), _sym("TenantFilter")}
    assert all(c["order_status"] == "UNRESOLVED" for c in chain), chain
