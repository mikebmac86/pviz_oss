// SPDX-License-Identifier: AGPL-3.0-only
import Link from "next/link";

export default function BlogPostNotFound() {
  return (
    <div className="mx-auto max-w-3xl px-6 py-16">
      <h1 className="text-2xl font-semibold tracking-tight">
        Post not found
      </h1>

      <p className="mt-4 text-muted-foreground">
        The blog post you’re looking for doesn’t exist, may have been renamed,
        or hasn’t been published yet.
      </p>

      <div className="mt-8">
        <Link
          href="/blog"
          className="text-sm hover:underline underline-offset-4"
        >
          ← Back to blog
        </Link>
      </div>
    </div>
  );
}
