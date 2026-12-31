// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/layout.tsx (site navigation, footer, title template) and app/blog/not-found.tsx (the 404 for a post).
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/blog/some-post" }));
vi.mock("next/image", () => ({
  // a plain <img> without Next's own props
  default: ({ src, alt }: { src: string; alt: string }) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={src} alt={alt} />
  ),
}));

import BlogLayout, { metadata } from "@/app/blog/layout";
import BlogPostNotFound from "@/app/blog/not-found";

describe("the blog layout", () => {
  it("wraps the page in the site navigation and footer", () => {
    const { container } = render(
      <BlogLayout>
        <p>Post body here</p>
      </BlogLayout>,
    );
    expect(screen.getByText("Post body here").closest("article.blog-content")).not.toBeNull();
    expect(screen.getAllByRole("link", { name: "Blog" }).some((a) => a.getAttribute("href") === "/blog")).toBe(true);
    expect(container.querySelector("footer")).not.toBeNull();
  });

  it("owns the page's main landmark, the skip link's target", () => {
    render(
      <BlogLayout>
        <p>Post body here</p>
      </BlogLayout>,
    );
    const main = screen.getByRole("main");
    expect(main).toHaveAttribute("id", "main");
    expect(main).toContainElement(screen.getByText("Post body here"));
  });

  it("titles every blog page as \"<page> | PViz Blog\"", () => {
    expect(metadata.title).toEqual({ default: "Blog", template: "%s | PViz Blog" });
    expect(metadata.description).toMatch(/dependency graphs/);
  });
});

describe("the post-not-found page", () => {
  it("says the post was not found and links back to the blog", () => {
    render(<BlogPostNotFound />);
    expect(screen.getByRole("heading", { level: 1, name: "Post not found" })).toBeInTheDocument();
    expect(screen.getByText(/doesn’t exist, may have been renamed/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to blog/i })).toHaveAttribute("href", "/blog");
  });
});
