// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/dashboard/faq/page.tsx
"use client";

import { useMemo, useState } from "react";
import Link from "next/link";

import { type FAQItem, FAQS as FAQs, SUPPORT_EMAIL } from "@/lib/faqContent";

const categories = Array.from(new Set(FAQs.map((faq) => faq.category)));

function buildSearchText(faq: FAQItem): string {
  return [
    faq.question,
    faq.category,
    typeof faq.answer === "string" ? faq.answer : "",
    faq.searchText ?? "",
  ]
    .join(" ")
    .toLowerCase();
}

export default function FAQPage() {
  const [openId, setOpenId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<string>("All");

  const normalizedSearch = searchQuery.trim().toLowerCase();

  const filteredFAQs = useMemo(() => {
    return FAQs.filter((faq) => {
      const matchesCategory =
        selectedCategory === "All" || faq.category === selectedCategory;
      const matchesSearch =
        normalizedSearch.length === 0 || buildSearchText(faq).includes(normalizedSearch);

      return matchesCategory && matchesSearch;
    });
  }, [normalizedSearch, selectedCategory]);

  function selectCategory(category: string) {
    setSelectedCategory(category);
    setOpenId(null);
  }

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">
          Frequently Asked Questions
        </h1>
        <p className="mt-1 text-sm text-slate-400">
          Help with running analyses, usage limits, results and the slicer.
        </p>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <div className="space-y-3">
          <label className="sr-only" htmlFor="faq-search">
            Search frequently asked questions
          </label>
          <input
            id="faq-search"
            type="text"
            placeholder="Search questions, topics, or error messages..."
            value={searchQuery}
            onChange={(event) => {
              setSearchQuery(event.target.value);
              setOpenId(null);
            }}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:border-emerald-600 focus:outline-none focus:ring-2 focus:ring-emerald-600/40"
          />

          <div className="flex flex-wrap gap-2" aria-label="FAQ categories">
            <button
              type="button"
              onClick={() => selectCategory("All")}
              className={`rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${
                selectedCategory === "All"
                  ? "bg-emerald-600 text-slate-950"
                  : "bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              All
            </button>
            {categories.map((category) => (
              <button
                key={category}
                type="button"
                onClick={() => selectCategory(category)}
                className={`rounded-full px-3 py-1.5 text-xs font-medium transition-colors ${
                  selectedCategory === category
                    ? "bg-emerald-600 text-slate-950"
                    : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                }`}
              >
                {category}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="space-y-3">
        {filteredFAQs.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-12 text-center">
            <p className="mb-2 text-sm text-slate-400">No questions found</p>
            <p className="text-xs text-slate-400">
              Try a different search term or category.
            </p>
          </div>
        ) : (
          filteredFAQs.map((faq) => {
            const isOpen = openId === faq.id;
            const answerId = `faq-answer-${faq.id}`;

            return (
              <div
                key={faq.id}
                className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900 transition-colors hover:border-slate-700"
              >
                <button
                  type="button"
                  onClick={() => setOpenId(isOpen ? null : faq.id)}
                  aria-expanded={isOpen}
                  aria-controls={answerId}
                  className="flex w-full items-start justify-between gap-4 p-4 text-left"
                >
                  <div className="flex-1">
                    <div className="mb-1 flex items-center gap-2">
                      <span className="text-xs font-medium text-emerald-400">
                        {faq.category}
                      </span>
                    </div>
                    <p className="text-sm font-medium text-slate-100">
                      {faq.question}
                    </p>
                  </div>
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 24 24"
                    className={`h-5 w-5 flex-shrink-0 text-slate-400 transition-transform ${
                      isOpen ? "rotate-180" : ""
                    }`}
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    aria-hidden="true"
                  >
                    <path d="M6 9l6 6 6-6" />
                  </svg>
                </button>

                {isOpen && (
                  <div
                    id={answerId}
                    role="region"
                    aria-label={faq.question}
                    className="border-t border-slate-800 px-4 pb-4 pt-4"
                  >
                    <div className="text-sm leading-relaxed text-slate-300">
                      {faq.answer}
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900 p-6">
        <div className="flex items-start gap-4">
          <div className="flex-shrink-0 rounded-lg bg-sky-950/30 p-3">
            <svg
              xmlns="http://www.w3.org/2000/svg"
              viewBox="0 0 24 24"
              className="h-6 w-6 text-sky-400"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              aria-hidden="true"
            >
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
          </div>
          <div className="flex-1">
            <h3 className="mb-1 text-sm font-semibold text-slate-100">
              Still have questions?
            </h3>
            <p className="mb-3 text-sm text-slate-400">
              Send the job ID, repository URL, and the error message if your question
              is related to a failed or stalled analysis.
            </p>
            <div className="flex flex-wrap gap-2">
              <a
                href={`mailto:${SUPPORT_EMAIL}`}
                className="inline-block rounded-md bg-emerald-600 px-4 py-2 text-sm font-medium text-slate-950 transition-colors hover:bg-emerald-500"
              >
                Email Support
              </a>
              <Link
                href="/account"
                className="inline-block rounded-md border border-slate-700 bg-slate-950 px-4 py-2 text-sm font-medium text-slate-200 transition-colors hover:bg-slate-900"
              >
                Account Settings
              </Link>
            </div>
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <h3 className="mb-3 text-sm font-semibold text-slate-100">Quick Links</h3>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Link
            href="/jobs/new"
            className="text-sm text-slate-400 transition-colors hover:text-emerald-400"
          >
            New Analysis →
          </Link>
          <Link
            href="/usage"
            className="text-sm text-slate-400 transition-colors hover:text-emerald-400"
          >
            Usage &amp; Limits →
          </Link>
          <Link
            href="/jobs"
            className="text-sm text-slate-400 transition-colors hover:text-emerald-400"
          >
            Your Analyses →
          </Link>
          <Link
            href="/account"
            className="text-sm text-slate-400 transition-colors hover:text-emerald-400"
          >
            Account →
          </Link>
        </div>
      </div>
    </div>
  );
}
