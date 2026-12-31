// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/[slug]/page.tsx
// REVISED — CSS variables replaced with slate tokens throughout

import type { ComponentProps } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { MDXRemote } from "next-mdx-remote/rsc";
import { getAllPosts, getPostBySlug, getAdjacentPosts } from "@/lib/blog";
import { calculateReadingTime } from "@/lib/api/reading-time";
import { formatPublishedAt } from "@/lib/showcase/format";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import { ArrowLeft, ArrowRight, Calendar, Clock } from "lucide-react";
import { SHARE_IMAGE } from "@/lib/seo";

type PageProps = {
  params: Promise<{ slug: string | string[] }>;
};

function normalizeSlug(slug: string | string[]): string {
  const raw = Array.isArray(slug) ? slug.join("/") : slug;
  // A malformed escape (`%E0%A4%A`) is not a post: keep it raw, so the lookup fails and the page answers 404.
  let decoded = raw;
  try {
    decoded = decodeURIComponent(raw);
  } catch {
    decoded = raw;
  }
  return decoded.trim().replace(/^\/+|\/+$/g, "");
}

export async function generateStaticParams() {
  const posts = getAllPosts();
  return posts.map((p) => ({ slug: p.slug }));
}

export async function generateMetadata({ params }: PageProps) {
  const { slug: rawSlug } = await params;
  const slug = normalizeSlug(rawSlug);
  try {
    const post = getPostBySlug(slug);
    return {
      title: post.title,
      description: post.description ?? undefined,
      alternates: { canonical: `/blog/${slug}` },
      openGraph: {
        title: post.title,
        description: post.description ?? undefined,
        type: "article",
        publishedTime: post.date,
        images: [SHARE_IMAGE],
      },
      twitter: {
        card: "summary_large_image",
        title: post.title,
        description: post.description ?? undefined,
        images: [SHARE_IMAGE.url],
      },
    };
  } catch {
    return { title: "Post not found" };
  }
}

export default async function BlogPostPage({ params }: PageProps) {
  const { slug: rawSlug } = await params;
  const slug = normalizeSlug(rawSlug);

  let post;
  try {
    post = getPostBySlug(slug);
  } catch (error) {
    console.error(`[Blog] Post not found: ${slug}`, error);
    notFound();
  }

  const adjacent = getAdjacentPosts(post.slug);
  const readingTime = calculateReadingTime(post.content);

  return (
    <>
      {/* Article Header */}
      <header className="border-b border-slate-700/60 bg-gradient-to-b from-slate-800/40 to-slate-900/0 -mx-6 px-6 py-12 sm:py-16 mb-12">

        {/* Breadcrumb */}
        <nav className="mb-8" aria-label="Breadcrumb">
          <ol className="flex items-center gap-2 text-sm text-slate-400 list-none p-0 m-0">
            <li>
              <Link href="/" className="hover:text-slate-300 transition-colors">Home</Link>
            </li>
            <li aria-hidden="true">
              <ArrowRight className="w-3 h-3" />
            </li>
            <li>
              <Link href="/blog" className="hover:text-slate-300 transition-colors">Blog</Link>
            </li>
            <li aria-hidden="true">
              <ArrowRight className="w-3 h-3" />
            </li>
            <li className="text-slate-300 font-medium truncate max-w-[200px] sm:max-w-none" aria-current="page">
              {post.title}
            </li>
          </ol>
        </nav>

        {/* Article meta */}
        <div className="space-y-6">
          <h1 className="text-4xl sm:text-5xl lg:text-6xl font-bold tracking-tight text-slate-50">
            {post.title}
          </h1>

          {post.description && (
            <p className="text-xl text-slate-400 leading-relaxed max-w-3xl">
              {post.description}
            </p>
          )}

          <div className="flex flex-wrap items-center gap-4 text-sm text-slate-400">
            <time dateTime={post.date} className="flex items-center gap-2">
              <Calendar className="w-4 h-4" />
              {formatPublishedAt(post.date)}
            </time>
            <span aria-hidden className="text-slate-600">•</span>
            <span className="flex items-center gap-2">
              <Clock className="w-4 h-4" />
              {readingTime} min read
            </span>
          </div>

          {post.tags?.length ? (
            <div className="flex flex-wrap gap-2 pt-2">
              {post.tags.map((tag) => (
                <span
                  key={tag}
                  className="inline-flex items-center rounded-full bg-emerald-500/10 border border-emerald-500/20 px-3 py-1 text-sm font-medium text-emerald-400"
                >
                  {tag}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </header>

      {/* Article Content */}
      <div>
        <article className="blog-content">
          <MDXRemote
            source={post.content}
            // Wide Markdown tables scroll inside the article on small screens (P1-V10).
            components={{
              // Scrollable code blocks are reachable with the keyboard.
              pre: (props: ComponentProps<"pre">) => <pre tabIndex={0} {...props} />,
              table: (props: ComponentProps<"table">) => (
                <div tabIndex={0} role="region" aria-label="Scrollable table" className="my-6 overflow-x-auto rounded-lg border border-slate-700/60">
                  <table {...props} className="w-full min-w-max border-collapse text-left text-sm [&_td]:border-t [&_td]:border-slate-800 [&_td]:px-3 [&_td]:py-2 [&_th]:px-3 [&_th]:py-2 [&_th]:font-semibold" />
                </div>
              ),
            }}
            options={{
              mdxOptions: {
                remarkPlugins: [remarkBreaks, remarkGfm],
              },
            }}
          />
        </article>

        {/* Article Footer */}
        <footer className="mt-16 space-y-8">

          {/* Prev / Next navigation */}
          {(adjacent.prev || adjacent.next) && (
            <nav className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-8 border-t border-slate-700/60">
              {adjacent.prev ? (
                <Link
                  href={`/blog/${adjacent.prev.slug}`}
                  className="group flex flex-col gap-2 p-6 rounded-xl border border-slate-700/60 bg-slate-800/40 hover:border-emerald-700/50 hover:bg-slate-800/60 transition-all"
                >
                  <span className="text-xs font-medium text-slate-400 uppercase tracking-wide flex items-center gap-1">
                    <ArrowLeft className="w-3 h-3" /> Previous Article
                  </span>
                  <span className="text-base font-semibold text-slate-200 group-hover:text-emerald-400 transition-colors line-clamp-2">
                    {adjacent.prev.title}
                  </span>
                </Link>
              ) : <div />}

              {adjacent.next ? (
                <Link
                  href={`/blog/${adjacent.next.slug}`}
                  className="group flex flex-col gap-2 p-6 rounded-xl border border-slate-700/60 bg-slate-800/40 hover:border-emerald-700/50 hover:bg-slate-800/60 transition-all text-right"
                >
                  <span className="text-xs font-medium text-slate-400 uppercase tracking-wide flex items-center justify-end gap-1">
                    Next Article <ArrowRight className="w-3 h-3" />
                  </span>
                  <span className="text-base font-semibold text-slate-200 group-hover:text-emerald-400 transition-colors line-clamp-2">
                    {adjacent.next.title}
                  </span>
                </Link>
              ) : <div />}
            </nav>
          )}

          {/* Back to blog */}
          <div className="pt-4 text-center">
            <Link
              href="/blog"
              className="inline-flex items-center gap-2 text-sm font-medium text-slate-400 hover:text-slate-200 transition-colors"
            >
              <ArrowLeft className="w-4 h-4" />
              Back to all articles
            </Link>
          </div>
        </footer>
      </div>

      {/* CTA — matches updated landing page messaging */}
      <section className="border-t border-slate-700/60 bg-slate-800/30 -mx-6 px-6 py-12 mt-16">
        <div className="text-center space-y-4">
          <h2 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-50">
            Try PViz on your own codebase
          </h2>
          <p className="text-lg text-slate-400 max-w-2xl mx-auto">
            Get dependency graphs, coupling signals, and an analysis bundle ready for
            your LLM, for GitHub, GitLab and Bitbucket repositories, free with an account.
          </p>
          <div className="flex flex-col sm:flex-row gap-4 justify-center pt-4">
            <Link
              href="/signup"
              className="inline-flex items-center justify-center gap-2 px-6 py-3 bg-emerald-600 hover:bg-emerald-500 text-slate-950 font-semibold rounded-lg transition-colors"
            >
              Start for free →
            </Link>
            <Link
              href="/showcase/2026-02-fastapi-progression"
              className="inline-flex items-center justify-center gap-2 px-6 py-3 border border-slate-700 bg-slate-900 hover:bg-slate-800 text-slate-200 font-medium rounded-lg transition-colors"
            >
              See a real analysis
            </Link>
          </div>
        </div>
      </section>
    </>
  );
}