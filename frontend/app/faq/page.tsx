// SPDX-License-Identifier: AGPL-3.0-only
// app/faq/page.tsx
"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { SiteNav } from "@/components/SiteNav";

import { FAQS as FAQs, SUPPORT_EMAIL } from "@/lib/faqContent";
import { SiteFooter } from "@/components/layout/SiteFooter";

const categories = Array.from(new Set(FAQs.map((f) => f.category)));

function normalizeText(value: string): string {
  return value.trim().toLowerCase();
}

export default function PublicFAQPage() {
  const [openId, setOpenId] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<string>("All");

  const filteredFAQs = useMemo(() => {
    const query = normalizeText(searchQuery);

    return FAQs.filter((faq) => {
      const answerText = typeof faq.answer === "string" ? faq.answer : "";
      const haystack = normalizeText(
        [faq.question, answerText, faq.searchText ?? "", faq.category].join(" "),
      );

      const matchesSearch = query.length === 0 || haystack.includes(query);
      const matchesCategory = selectedCategory === "All" || faq.category === selectedCategory;

      return matchesSearch && matchesCategory;
    });
  }, [searchQuery, selectedCategory]);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      {/* Navigation */}
      <SiteNav />

      {/* Content */}
      <main id="main" tabIndex={-1} className="outline-none max-w-4xl mx-auto px-6 py-12 space-y-6">
        {/* Header */}
        <div>
          <p className="text-sm font-medium text-emerald-400 mb-2">PViz FAQ</p>
          <h1 className="text-3xl font-bold tracking-tight mb-2">
            Frequently Asked Questions
          </h1>
          <p className="text-slate-400">
            Answers about the free service, repository analysis, limits, results, privacy and recent service changes.
          </p>
        </div>

        {/* Search and Filter */}
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
          <div className="space-y-3">
            <div>
              <label htmlFor="faq-search" className="sr-only">
                Search frequently asked questions
              </label>
              <input
                id="faq-search"
                type="text"
                placeholder="Search questions..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-emerald-600/40 focus:border-emerald-600"
              />
            </div>

            <div className="flex flex-wrap gap-2" aria-label="FAQ categories">
              <button
                type="button"
                onClick={() => {
                  setSelectedCategory("All");
                  setOpenId(null);
                }}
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
                  type="button"
                  key={category}
                  onClick={() => {
                    setSelectedCategory(category);
                    setOpenId(null);
                  }}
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
        </section>

        {/* FAQ List */}
        <section className="space-y-3" aria-live="polite">
          {filteredFAQs.length === 0 ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-12 text-center">
              <p className="text-sm text-slate-400 mb-2">No questions found</p>
              <p className="text-xs text-slate-400">Try adjusting your search or filters.</p>
            </div>
          ) : (
            filteredFAQs.map((faq) => {
              const isOpen = openId === faq.id;
              const panelId = `faq-panel-${faq.id}`;
              const buttonId = `faq-button-${faq.id}`;

              return (
                <article
                  key={faq.id}
                  className="rounded-xl border border-slate-800 bg-slate-900/50 overflow-hidden hover:border-slate-700 transition-colors"
                >
                  <button
                    id={buttonId}
                    type="button"
                    aria-expanded={isOpen}
                    aria-controls={panelId}
                    onClick={() => setOpenId(isOpen ? null : faq.id)}
                    className="w-full flex items-start justify-between gap-4 p-4 text-left"
                  >
                    <div className="flex-1">
                      <div className="flex items-center gap-2 mb-1">
                        <span className="text-xs font-medium text-emerald-400">{faq.category}</span>
                      </div>
                      <h2 className="text-sm font-medium text-slate-100">{faq.question}</h2>
                    </div>
                    <svg
                      xmlns="http://www.w3.org/2000/svg"
                      viewBox="0 0 24 24"
                      className={`h-5 w-5 text-slate-400 flex-shrink-0 transition-transform ${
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
                      id={panelId}
                      role="region"
                      aria-labelledby={buttonId}
                      className="px-4 pb-4 border-t border-slate-800 pt-4"
                    >
                      <div className="text-sm text-slate-300 leading-relaxed">{faq.answer}</div>
                    </div>
                  )}
                </article>
              );
            })
          )}
        </section>

        {/* Contact Support */}
        <section className="rounded-xl border border-slate-800 bg-slate-900/50 p-6">
          <div className="flex items-start gap-4">
            <div className="rounded-lg bg-sky-950/30 p-3 flex-shrink-0">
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
              <h3 className="text-sm font-semibold text-slate-100 mb-1">Still have questions?</h3>
              <p className="text-sm text-slate-400 mb-3">
                Send us a message, or create a free account and analyze a repository, public or private.
              </p>
              <div className="flex flex-wrap gap-2">
                <a
                  href={`mailto:${SUPPORT_EMAIL}`}
                  className="inline-block rounded-md bg-emerald-600 px-4 py-2 text-sm font-medium text-slate-950 hover:bg-emerald-500 transition-colors"
                >
                  Email Support
                </a>
                <Link
                  href="/signup"
                  className="inline-block rounded-md border border-slate-700 bg-slate-950 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-900 transition-colors"
                >
                  Sign Up Free
                </Link>
              </div>
            </div>
          </div>
        </section>
      </main>

      <SiteFooter className="mt-20" />
    </div>
  );
}
