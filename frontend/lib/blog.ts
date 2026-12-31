// SPDX-License-Identifier: AGPL-3.0-only
// lib/blog.ts
import fs from "node:fs";
import path from "node:path";
import matter from "gray-matter";

export type BlogPostMeta = {
  slug: string;
  title: string;
  date: string; // Prefer YYYY-MM-DD
  description?: string;
  tags?: string[];
  draft?: boolean;
};

export type BlogPost = BlogPostMeta & {
  content: string; // raw MDX body (no frontmatter)
};

const BLOG_DIR = path.join(process.cwd(), "content", "blog");

function ensureBlogDir(): void {
  if (!fs.existsSync(BLOG_DIR)) {
    throw new Error(
      `Blog directory not found at ${BLOG_DIR}. Expected: content/blog/*.md(x)`
    );
  }
}

function isMarkdownFile(file: string): boolean {
  return file.endsWith(".md") || file.endsWith(".mdx");
}

/**
 * Normalize a slug-like input so lookups are resilient to:
 * - accidental leading/trailing slashes
 * - URL-encoding differences
 * - stray whitespace
 */
function normalizeSlug(s: string): string {
  // decodeURIComponent can throw on malformed input; fall back to raw.
  let decoded = s;
  try {
    decoded = decodeURIComponent(s);
  } catch {
    decoded = s;
  }
  return decoded.trim().replace(/^\/+|\/+$/g, "");
}

function normalizeTags(tags: unknown): string[] {
  if (!tags) return [];
  if (Array.isArray(tags))
    return tags.map(String).map((t) => t.trim()).filter(Boolean);
  if (typeof tags === "string") {
    // allow "a, b, c"
    return tags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
  }
  return [];
}

function coerceBool(v: unknown): boolean | undefined {
  if (typeof v === "boolean") return v;
  if (typeof v === "string") {
    const s = v.toLowerCase().trim();
    if (s === "true") return true;
    if (s === "false") return false;
  }
  return undefined;
}

function assertRequiredString(
  obj: Record<string, unknown>,
  key: string,
  file: string
): string {
  const v = obj[key];
  if (typeof v !== "string" || !v.trim()) {
    throw new Error(`Post ${file} missing required frontmatter: "${key}"`);
  }
  return v.trim();
}

function parseFrontmatter(fileName: string, raw: string): BlogPost {
  const { data, content } = matter(raw);
  const fm = data as Record<string, unknown>;

  const slug = assertRequiredString(fm, "slug", fileName);
  const title = assertRequiredString(fm, "title", fileName);
  const date = assertRequiredString(fm, "date", fileName);

  const description =
    typeof fm.description === "string" ? fm.description.trim() : undefined;

  const tags = normalizeTags(fm.tags ?? fm.keywords);
  const draft = coerceBool(fm.draft);

  return {
    slug,
    title,
    date,
    description,
    tags,
    draft,
    content: content ?? "",
  };
}

function safeTime(dateStr: string): number {
  // Prefer YYYY-MM-DD. Fallback to Date.parse.
  // If invalid, treat as very old (sort last).
  const t = Date.parse(dateStr);
  return Number.isFinite(t) ? t : 0;
}

function listPostFiles(): string[] {
  ensureBlogDir();
  return fs.readdirSync(BLOG_DIR).filter(isMarkdownFile);
}

/**
 * Returns all post metadata sorted by date desc (newest first).
 * Drafts are excluded in production by default.
 */
export function getAllPosts(opts?: { includeDrafts?: boolean }): BlogPostMeta[] {
  const includeDrafts =
    opts?.includeDrafts ?? process.env.NODE_ENV !== "production";

  const files = listPostFiles();
  const posts = files.map((file) => {
    const full = path.join(BLOG_DIR, file);
    const raw = fs.readFileSync(full, "utf8");
    const parsed = parseFrontmatter(file, raw);

    const meta: BlogPostMeta = {
      slug: parsed.slug,
      title: parsed.title,
      date: parsed.date,
      description: parsed.description,
      tags: parsed.tags,
      draft: parsed.draft,
    };
    return meta;
  });

  const filtered = includeDrafts ? posts : posts.filter((p) => !p.draft);

  filtered.sort((a, b) => safeTime(b.date) - safeTime(a.date));
  return filtered;
}

/**
 * Returns all slugs for generateStaticParams().
 */
export function getAllSlugs(opts?: { includeDrafts?: boolean }): string[] {
  return getAllPosts(opts).map((p) => p.slug);
}

/**
 * Loads a single post (meta + raw MDX content) by slug.
 * Throws if not found.
 */
export function getPostBySlug(
  slug: string,
  opts?: { includeDrafts?: boolean }
): BlogPost {
  const includeDrafts =
    opts?.includeDrafts ?? process.env.NODE_ENV !== "production";

  const wanted = normalizeSlug(slug);
  const files = listPostFiles();

  for (const file of files) {
    const full = path.join(BLOG_DIR, file);
    const raw = fs.readFileSync(full, "utf8");
    const parsed = parseFrontmatter(file, raw);

    if (normalizeSlug(parsed.slug) === wanted) {
      if (!includeDrafts && parsed.draft) {
        throw new Error(
          `Post "${wanted}" is marked draft and drafts are disabled.`
        );
      }
      return parsed;
    }
  }

  throw new Error(`Post not found for slug: "${wanted}"`);
}

/**
 * Optional helper: get previous/next post by date (for nav links).
 */
export function getAdjacentPosts(
  slug: string,
  opts?: { includeDrafts?: boolean }
): { prev: BlogPostMeta | null; next: BlogPostMeta | null } {
  const posts = getAllPosts(opts);
  const wanted = normalizeSlug(slug);
  const idx = posts.findIndex((p) => normalizeSlug(p.slug) === wanted);

  if (idx === -1) return { prev: null, next: null };

  const next = idx > 0 ? posts[idx - 1] : null; // newer
  const prev = idx < posts.length - 1 ? posts[idx + 1] : null; // older

  return { prev, next };
}
