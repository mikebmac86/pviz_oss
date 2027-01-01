// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// Who can reach the 3D viewer: the samples page is open to everyone; the page that loads a slice of your own is under
// /slices, which the proxy sends an anonymous visitor away from. (The samples themselves are static files, open to both.)
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { proxy } from "@/proxy";

const go = (path: string, session?: string) =>
  proxy(new NextRequest(`https://pvizgenerator.com${path}`, session ? { headers: { cookie: `pviz_auth=${session}` } } : undefined));
const passes = (r: Response) => r.headers.get("x-middleware-next") === "1";

describe("the 3D viewer's two pages", () => {
  it("the samples page is open to an anonymous visitor", async () => {
    expect(passes(await go("/slice-viewer"))).toBe(true);
  });

  it("the samples are static files, open to an anonymous visitor (they belong to both pages)", async () => {
    expect(passes(await go("/samples/slice-viewer/index.json"))).toBe(true);
  });

  it("the page that loads your own slice sends an anonymous visitor to log in, and back afterwards", async () => {
    const r = await go("/slices/viewer");
    expect(r.status).toBe(307);
    const to = new URL(r.headers.get("location") ?? "");
    expect(to.pathname).toBe("/login");
    expect(to.searchParams.get("next")).toBe("/slices/viewer");
  });

  it("lets a visitor with a session through, and keeps the page out of caches", async () => {
    const r = await go("/slices/viewer", "a-session");
    expect(passes(r)).toBe(true);
    expect(r.headers.get("cache-control")).toMatch(/no-store/);
  });
});
