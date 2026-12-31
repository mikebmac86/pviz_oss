// SPDX-License-Identifier: AGPL-3.0-only
// Keyboard users can skip the navigation on every page: the public nav starts with a skip link, and every page's
// <main> carries the id it points at. (The signed-in shell has its own skip link in DashboardShell.)
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import AuthLayout from "@/app/(auth)/layout";
import { SiteNav } from "@/components/SiteNav";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));

const ROOT = resolve(__dirname, "../..");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return sources(p);
    return /\.tsx$/.test(name) ? [p] : [];
  });
}

describe("skip link and main landmark", () => {
  it("the public nav begins with a skip link to #main", () => {
    render(<SiteNav />);
    const link = screen.getByRole("link", { name: "Skip to content" });
    expect(link).toHaveAttribute("href", "#main");
    const all = screen.getAllByRole("link");
    expect(all[0]).toBe(link); // first in tab order
  });

  it("the sign-in and sign-up layout has one too, ahead of its logo link", () => {
    render(
      <AuthLayout>
        <p>form</p>
      </AuthLayout>,
    );
    const links = screen.getAllByRole("link");
    expect(links[0]).toHaveAccessibleName("Skip to content");
    expect(links[0]).toHaveAttribute("href", "#main");
    expect(screen.getByRole("main")).toHaveAttribute("id", "main");
  });

  it("every <main> in the app is the skip link's target", () => {
    const missing: string[] = [];
    for (const file of [...sources(join(ROOT, "app")), ...sources(join(ROOT, "components"))]) {
      for (const m of readFileSync(file, "utf8").matchAll(/<main\b[^>]*>/g)) {
        if (!m[0].includes('id="main"')) missing.push(`${file.replace(ROOT, "")}: ${m[0]}`);
      }
    }
    expect(missing).toEqual([]);
  });
});
