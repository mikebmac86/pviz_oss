// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/page.tsx
// REVISED — matches slate design system

import Link from "next/link";
import { getAllPosts } from "@/lib/blog";
import { BLOG_TOPICS, postHasTopic, topicBySlug } from "@/lib/blogTopics";
import { formatPublishedAt } from "@/lib/showcase/format";
import { ArrowRight } from "lucide-react";

export const metadata = {
  title: "Blog",
  alternates: { canonical: "/blog" },
  description:
    "Essays on dependency graphs, coupling, circular dependencies, and understanding large codebases.",
};

type PageProps = {
  searchParams?: Promise<{ topic?: string | string[] }>;
};

export default async function BlogPage({ searchParams }: PageProps = {}) {
  const { topic: rawTopic } = (await searchParams) ?? {};
  // An unknown topic lists every post, as /blog does.
  const topic = topicBySlug(Array.isArray(rawTopic) ? rawTopic[0] : rawTopic);
  const posts = getAllPosts().filter((p) => !topic || postHasTopic(p, topic));
  const sortedPosts = [...posts].sort(
    (a, b) => new Date(b.date).getTime() - new Date(a.date).getTime()
  );

  return (
    <div className="space-y-16">

      {/* Header */}
      <header className="space-y-4">
        <div className="inline-flex items-center gap-2 rounded-full border border-emerald-800/60 bg-emerald-950/30 px-4 py-1.5">
          <span className="h-2 w-2 rounded-full bg-emerald-400" />
          <span className="text-sm text-emerald-300">Writing on software architecture</span>
        </div>
        <h1 className="text-4xl sm:text-5xl font-bold tracking-tight text-slate-50">
          Blog
        </h1>
        <p className="text-lg sm:text-xl text-slate-400 max-w-3xl leading-relaxed">
          Writing about software structure, dependency graphs, coupling, circular
          dependencies, and different approaches to understanding large codebases.
        </p>
      </header>

      {topic ? (
        <p className="text-slate-400">
          Posts on <span className="text-slate-200 font-medium">{topic.label}</span>
          {" · "}
          <Link href="/blog" className="text-emerald-400 hover:text-emerald-300">
            All posts
          </Link>
        </p>
      ) : null}

      {/* Posts */}
      {sortedPosts.length === 0 ? (
        <div className="py-12 text-center">
          <p className="text-slate-400">{topic ? "No posts on this topic yet." : "No posts yet. Check back soon!"}</p>
        </div>
      ) : (
        <section>
          <div className="space-y-0">
            {sortedPosts.map((post, index) => (
              <article
                key={post.slug}
                className={`group relative ${
                  index !== sortedPosts.length - 1
                    ? "pb-10 mb-10 border-b border-slate-700/50"
                    : ""
                }`}
              >
                <Link href={`/blog/${post.slug}`} className="block">
                  <div className="space-y-3">

                    {/* Date */}
                    <div className="flex items-center gap-3 text-sm text-slate-400">
                      <time dateTime={post.date}>
                        {formatPublishedAt(post.date)}
                      </time>
                    </div>

                    {/* Title */}
                    <h2 className="text-2xl sm:text-3xl font-semibold tracking-tight text-slate-50 group-hover:text-emerald-400 transition-colors">
                      {post.title}
                    </h2>

                    {/* Description */}
                    {post.description && (
                      <p className="text-base sm:text-lg text-slate-400 leading-relaxed">
                        {post.description}
                      </p>
                    )}

                    {/* Tags */}
                    {post.tags?.length ? (
                      <div className="flex flex-wrap gap-2 pt-1">
                        {post.tags.map((tag) => (
                          <span
                            key={tag}
                            className="inline-flex items-center rounded-md bg-slate-800 border border-slate-700/60 px-3 py-1 text-sm text-slate-400"
                          >
                            {tag}
                          </span>
                        ))}
                      </div>
                    ) : null}

                    {/* Read more */}
                    <div className="flex items-center gap-2 text-emerald-400 font-medium opacity-0 group-hover:opacity-100 transition-opacity pt-1">
                      <span>Read article</span>
                      <ArrowRight className="w-4 h-4 transition-transform group-hover:translate-x-1" />
                    </div>
                  </div>
                </Link>
              </article>
            ))}
          </div>
        </section>
      )}

      {/* Topics */}
      <section className="pt-8 border-t border-slate-700/50">
        <h2 className="text-lg font-semibold text-slate-200 mb-4">Topics</h2>
        <div className="flex flex-wrap gap-3">
          {BLOG_TOPICS.map((t) => (
            <Link
              key={t.slug}
              href={`/blog?topic=${t.slug}`}
              aria-current={topic?.slug === t.slug ? "page" : undefined}
              className="inline-flex items-center rounded-full border border-slate-700 px-4 py-2 text-sm font-medium text-slate-300 hover:border-emerald-700/60 hover:text-emerald-400 hover:bg-emerald-950/20 transition-colors aria-[current=page]:border-emerald-700/60 aria-[current=page]:text-emerald-400"
            >
              {t.label}
            </Link>
          ))}
        </div>
      </section>

      {/* CTA */}
      <section className="rounded-2xl border border-emerald-800/40 bg-emerald-950/20 p-8">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-6">
          <div>
            <h2 className="text-xl font-semibold text-slate-50 mb-2">
              Try PViz on your own codebase
            </h2>
            <p className="text-sm text-slate-400 leading-relaxed max-w-lg">
              Get dependency graphs, architectural insights, and an analysis bundle
              ready for your LLM, for GitHub, GitLab and Bitbucket repositories, free with an account.
            </p>
          </div>
          <div className="flex flex-col sm:flex-row gap-3 flex-shrink-0">
            <Link
              href="/signup"
              className="inline-flex items-center justify-center gap-2 rounded-lg bg-emerald-600 px-6 py-3 text-sm font-semibold text-slate-950 hover:bg-emerald-500 transition-colors"
            >
              Start for free →
            </Link>
            <Link
              href="/showcase/2026-02-fastapi-progression"
              className="inline-flex items-center justify-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-6 py-3 text-sm font-medium text-slate-200 hover:bg-slate-800 transition-colors"
            >
              See a real analysis
            </Link>
          </div>
        </div>
      </section>
    </div>
  );
}