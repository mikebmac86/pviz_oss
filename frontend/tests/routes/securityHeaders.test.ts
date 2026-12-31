// SPDX-License-Identifier: AGPL-3.0-only
import { describe, expect, it } from "vitest";
import nextConfig from "../../next.config";

// 2026-12 security review: the main site sent no Strict-Transport-Security (the API host did).
describe("global security headers", () => {
  async function globalHeaders(): Promise<Record<string, string>> {
    const rules = await nextConfig.headers!();
    const rule = rules.find((r) => r.source === "/(.*)");
    expect(rule, "a rule for every route").toBeDefined();
    return Object.fromEntries(rule!.headers.map((h) => [h.key, h.value]));
  }

  it("every route is HTTPS-only for 30 days, and cannot be framed", async () => {
    const h = await globalHeaders();
    expect(h["Strict-Transport-Security"]).toBe("max-age=2592000");   // 30 days; raise once it has run cleanly
    expect(h["Content-Security-Policy"]).toContain("frame-ancestors 'none'");
    expect(h["X-Frame-Options"]).toBe("DENY");
  });

  it("does not extend HSTS to subdomains or ask for preloading", async () => {
    const h = await globalHeaders();
    expect(h["Strict-Transport-Security"]).not.toMatch(/includeSubDomains|preload/i);
  });
});
