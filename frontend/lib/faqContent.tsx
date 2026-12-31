// SPDX-License-Identifier: AGPL-3.0-only
// lib/faqContent.tsx — the FAQ of the free PViz service, shared by /faq and /dashboard/faq.
//
// Describes only what the service does today (API contract v2, PVIZ-RELAUNCH-007/008).
// Statements marked OWNER-REVIEW in validation/P6/OWNER_DECISIONS.md need owner approval
// before production (quota figures are deliberately not stated here; the usage page shows
// each account's actual limits).
import Link from "next/link";
import type { ReactNode } from "react";
import { OPEN_SOURCE_REPO_URL } from "@/lib/openSource";

export type FAQItem = {
  id: string;
  question: string;
  answer: string | ReactNode;
  category: string;
  searchText?: string;
};

export const SUPPORT_EMAIL = "mikemc@pvizgenerator.com";

const a = "text-emerald-300 underline underline-offset-4 hover:no-underline";

export const FAQS: FAQItem[] = [
  // Overview
  {
    id: "what-is-pviz",
    category: "Overview",
    question: "What is PViz?",
    answer:
      "PViz analyzes a code repository and produces structured outputs that describe its files, dependencies, imports, cycles, metrics, symbols and frameworks. You can use them for code review, refactoring, onboarding, documentation, or as context for the AI assistant you already use.",
    searchText: "dependency graph repository analysis static analysis architecture",
  },
  {
    id: "is-it-free",
    category: "Overview",
    question: "Is PViz free?",
    answer:
      "Yes. PViz is free to use with an account. To keep it available for everyone, each account has fair-use limits on the number of analyses and slices and on repository size. Your usage page shows your exact limits and when used allowance frees up.",
    searchText: "price cost free limits quota",
  },
  {
    id: "open-source",
    category: "Overview",
    question: "Is PViz open source? Can I run it myself?",
    answer: (
      <>
        Yes. PViz is free software under the GNU AGPL-3.0, and the source for the analyzer, the API and this website is
        on{" "}
        <a href={OPEN_SOURCE_REPO_URL} target="_blank" rel="noopener noreferrer" className={a}>
          GitHub
        </a>
        . You can read it, run your own copy, or send a fix. The README shows how to analyze a repository from the
        command line with Docker. The software&apos;s licence is separate from the Terms, which cover use of this hosted
        service.
      </>
    ),
    searchText: "open source license licence agpl github source code self host run locally docker command line",
  },
  {
    id: "what-does-pviz-produce",
    category: "Overview",
    question: "What does an analysis produce?",
    answer: (
      <>
        <p className="mb-2">A completed analysis provides:</p>
        <ul className="list-inside list-disc space-y-1 text-sm">
          <li>An analysis bundle in JSON with file and module nodes, dependency edges, import summaries, cycles, metrics and language facts</li>
          <li>A call graph, with calls the analyzer could not settle listed separately as candidates (see “What are candidate calls?”)</li>
          <li>Links between services in the repository: HTTP and gRPC calls to the handlers that serve them, and messages and background jobs from the code that sends them to the code that consumes them</li>
          <li>Per-directory coupling, and the result of your own architecture rules when the repository has them (see “Can PViz check architecture rules?”)</li>
          <li>Access to the slicer, which generates focused views of the analysis</li>
        </ul>
      </>
    ),
    searchText: "bundle json start here output call graph cross-service http grpc queue kafka rabbitmq celery sidekiq job coupling",
  },
  {
    id: "candidate-calls",
    category: "Results & Slicer",
    question: "What are candidate calls?",
    answer:
      "Some calls cannot be settled from the source alone, for example a method called on a value whose type the analyzer cannot see. When exactly one function or method in the repository has the called name, and it is not a common standard-library name, the bundle lists that pairing in a separate list of candidates (for Go, also the one type in the repository that implements the interface being called). A candidate is a likely target, not a proven one, and it can be wrong. Candidates are never mixed into the resolved call graph or its statistics. They are used in two places, each labelled: the affected-tests slice follows them only when you tick “Also follow candidate calls” and marks the tests it finds that way as candidate results, and a method that only candidate calls point to is still listed as possibly unused, with lower confidence.",
    searchText: "candidate edges unresolved calls guess dynamic dispatch",
  },
  {
    id: "architecture-rules",
    category: "Results & Slicer",
    question: "Can PViz check architecture rules?",
    answer: (
      <>
        <p className="mb-2">
          Yes. Add a <code>.pviz/rules.yml</code> file (or <code>.yaml</code> / <code>.json</code>) to the repository, and
          each analysis reports which file dependencies break your rules. There are four kinds of rule:
        </p>
        <ul className="mb-2 list-inside list-disc space-y-1 text-sm">
          <li><strong>forbid</strong>: files matching one path pattern must not depend on files matching another</li>
          <li><strong>allow_only</strong>: files matching a pattern may depend only on the listed paths</li>
          <li><strong>no_cycles</strong>: no import cycles among the matching files</li>
          <li><strong>max_fan_in</strong>: no matching file is imported by more than a set number of files</li>
        </ul>
        <pre className="mb-2 overflow-x-auto rounded bg-slate-900 p-3 text-xs">{`rules:
  - name: ui-does-not-touch-db
    forbid: {from: "src/ui/**", to: "src/db/**"}
  - name: core-is-acyclic
    no_cycles: "src/core/**"`}</pre>
        <p className="mb-2">
          In a pattern, <code>*</code> matches within one path segment and <code>**</code> (as a whole segment) matches
          any number of directories. A rule that cannot be read is reported in the results, and a broken rules file
          never fails the analysis. Without a rules file, the bundle still reports coupling for every directory.
        </p>
        <p>
          Limits: the rules file can be up to 256 KB with up to 100 rules, a pattern up to 256 characters, and the
          bundle lists the first 2,000 violations (the totals per rule are always complete).
        </p>
      </>
    ),
    searchText: "architecture rules layers forbid allow cycles fan-in coupling instability violations lint",
  },
  {
    id: "explorer",
    category: "Results & Slicer",
    question: "Can I browse a bundle or compare two analyses?",
    answer: (
      <>
        Yes. Open the{" "}
        <Link href="/explorer" className={a}>
          explorer
        </Link>{" "}
        and choose a downloaded <code>bundle.json</code>. You can browse files, what each depends on, what depends on
        it, its resolved calls and its import cycle. Add a second bundle from an earlier analysis to see which files were
        added, removed or changed, which dependencies and calls were added or removed, and which import cycles are new,
        changed or resolved. Changed files are detected from a content hash recorded per file; bundles made before
        3 December 2026 record it for Python and Go files only, and the explorer says how many files it could not
        compare. The files are read in your browser and are not uploaded; a bundle larger than 400 MB cannot be opened
        there.
      </>
    ),
    searchText: "explorer browse compare diff two runs bundle viewer",
  },
  {
    id: "languages",
    category: "Overview",
    question: "Which languages are supported?",
    answer:
      "Python, JavaScript and TypeScript, Go, Java, Kotlin, Rust, Ruby, C# and PHP. C and C++ are analyzed without building the project: clang's front end parses each source file with include paths inferred from the repository and binds its calls; code it cannot parse that way (a missing generated header, a branch the build configuration would select) is read from the syntax. Swift and Scala are analyzed from their syntax: files, imports, types, functions and calls through declared types, without a compiler's type information, so fewer of their calls are resolved. Repositories that mix these languages are analyzed together.",
    searchText: "language python typescript javascript go java kotlin rust ruby csharp c# php c c++ cpp swift scala",
  },

  // Account
  {
    id: "account-needed",
    category: "Account & Sign-in",
    question: "Do I need an account?",
    answer:
      "Yes. Analyses run under your account so that usage limits can be applied fairly and your results stay private to you. You can sign up with an email address, or sign in with GitHub or Google.",
  },
  {
    id: "verify-email",
    category: "Account & Sign-in",
    question: "Why do I have to verify my email address?",
    answer:
      "Analyses and slices are only available to verified accounts. Signing up asks for your email address only: open the link in the verification email and choose your password there, which also proves the address is yours. If the link expired or did not arrive, sign up again with the same address and we will send a new one (the newest link is the one that works).",
    searchText: "verification link email unverified resend password choose",
  },
  {
    id: "oauth-access",
    category: "Account & Sign-in",
    question: "What does GitHub or Google sign-in give PViz access to?",
    answer:
      "Only your account identity and verified email address. PViz does not request access to your repositories through sign-in. To analyze a private repository you provide a separate access token for that analysis (see “How do I analyze a private repository?”).",
    searchText: "oauth github google permissions scope",
  },
  {
    id: "password",
    category: "Account & Sign-in",
    question: "How do I change or reset my password?",
    answer:
      "Signed in: use Account settings. Changing the password keeps you signed in on this device and signs out every other session. Signed out: use “Forgot password” on the sign-in page. Accounts created with GitHub or Google can set a password the same way.",
    searchText: "password reset forgot change sessions",
  },

  // Analyses
  {
    id: "which-repositories",
    category: "Analyzing Repositories",
    question: "Which repositories can I analyze?",
    answer:
      "Repositories on GitHub, GitLab.com or Bitbucket Cloud, by address (https://github.com/owner/name, https://gitlab.com/group/subgroup/name or https://bitbucket.org/workspace/name) or by owner/name with the host chosen on the new-analysis page, optionally with a branch, tag or commit. Public repositories need nothing else. A private repository needs an access token with read access from its host, which you add on the new-analysis page. Self-hosted GitLab or Bitbucket servers and other git hosts are not supported yet.",
    searchText: "public private github gitlab bitbucket host url branch tag commit token",
  },
  {
    id: "private-repositories",
    category: "Analyzing Repositories",
    question: "How do I analyze a private repository, and is my token safe?",
    answer:
      "Tick “This is a private repository” on the new-analysis page and paste an access token from the repository’s host. Create one limited to that repository where the host allows it (a GitHub fine-grained token, a GitLab token with only the read_repository scope, or a Bitbucket API token with read access), read-only and with a short expiry. PViz uses it only to download the repository for that analysis. It is sent once over HTTPS, kept encrypted for a few hours at most, deleted when the analysis ends or is canceled, and never stored in our database, our logs or your browser. You can revoke the token on its host at any time. If the token expires before the analysis starts, the analysis fails without counting against your allowance; submit it again. The results of a private repository are visible only to your account and are deleted after the retention period.",
    searchText: "private repository token pat personal access token fine-grained secret security safe",
  },
  {
    id: "how-long",
    category: "Analyzing Repositories",
    question: "How long does an analysis take?",
    answer:
      "Small and medium repositories usually finish within a few minutes once they start. When many analyses are running, yours waits in the queue and starts automatically; you can leave the page while it waits.",
    searchText: "time queue queued running wait",
  },
  {
    id: "statuses",
    category: "Analyzing Repositories",
    question: "What do the analysis statuses mean?",
    answer: (
      <ul className="list-inside list-disc space-y-1 text-sm">
        <li><strong>Queued</strong>: accepted and waiting for a free analysis slot</li>
        <li><strong>Running</strong>: downloading and analyzing the repository</li>
        <li><strong>Completed</strong>: results are ready to download and slice</li>
        <li><strong>Failed</strong>: the analysis could not finish; the page explains why</li>
        <li><strong>Canceling / Canceled</strong>: you canceled it; it stops at its next checkpoint</li>
      </ul>
    ),
    searchText: "status queued running completed failed canceled",
  },
  {
    id: "too-large",
    category: "Analyzing Repositories",
    question: "Why was my repository refused as too large?",
    answer:
      "Each account has limits on lines of code, number of source files and checkout size. The repository is measured after it is downloaded, so an oversized repository is refused at that point. Refused submissions do not use your analysis allowance, but repeated refusals within a day are limited.",
    searchText: "too large sloc files size limit refused rejected",
  },
  {
    id: "duplicate-submit",
    category: "Analyzing Repositories",
    question: "What if I click Submit twice or my connection drops?",
    answer:
      "Each submission carries a unique key, so retrying the same submission never creates a second analysis. If the confirmation was delayed, the analysis page tells you; you do not need to submit again.",
    searchText: "duplicate double click retry timeout idempotency",
  },

  // Usage & limits
  {
    id: "limits",
    category: "Usage & Limits",
    question: "What limits apply to my account?",
    answer: (
      <>
        Limits cover how many analyses you can run at the same time, per rolling 24 hours and per rolling 30 days; how
        many slices you can generate; and the size of repositories. New accounts have a lower allowance on their first
        day. See your{" "}
        <Link href="/usage" className={a}>
          usage page
        </Link>{" "}
        for your exact limits.
      </>
    ),
    searchText: "limit quota allowance usage rolling",
  },
  {
    id: "rolling-windows",
    category: "Usage & Limits",
    question: "When does my allowance reset?",
    answer:
      "Limits use rolling windows, not calendar days: each analysis counts for 24 hours (and 30 days) from when it started. The usage page shows when your oldest counted analysis frees up.",
    searchText: "reset window midnight rolling 24 hours",
  },
  {
    id: "what-counts",
    category: "Usage & Limits",
    question: "Do failed or canceled analyses count against my allowance?",
    answer:
      "Analyses that are queued, running or completed count. Analyses you cancel, and analyses that fail because of a problem on our side, do not. A repository refused for exceeding a limit does not count either, but repeated refusals within a day are limited. Each analysis page states whether that attempt counted.",
    searchText: "failed canceled refund counted usage",
  },
  {
    id: "service-busy",
    category: "Usage & Limits",
    question: "Why does it say the service is at capacity?",
    answer:
      "PViz runs a limited number of analyses at the same time and per day across all users. When that capacity is in use, new submissions are refused for a short time; the message says when to try again.",
    searchText: "capacity busy unavailable try again later",
  },

  // Results
  {
    id: "downloads",
    category: "Results & Slicer",
    question: "How do I download the results?",
    answer:
      "Open the analysis and use the download buttons. Each download link is created when you click it and is valid for a short time, so links are not meant to be shared or bookmarked.",
    searchText: "download link expired presigned",
  },
  {
    id: "retention",
    category: "Results & Slicer",
    question: "How long are results kept?",
    answer:
      "Results are kept for a limited period and then deleted automatically; the analysis page shows the date. After that, run the analysis again to get fresh results.",
    searchText: "retention expire deleted keep",
  },
  {
    id: "slicer",
    category: "Results & Slicer",
    question: "What is the slicer?",
    answer:
      "The slicer generates smaller, focused outputs from a completed analysis: node and edge summaries, cycles, directories, tests, hubs, entrypoints, blast radius of a node, language facts, symbol lists and details, frameworks, call diagnostics and affected tests. The slicer page lists the views available for each analysis.",
    searchText: "slice slicer blast radius hubs cycles frameworks symbols",
  },
  {
    id: "use-with-ai",
    category: "Results & Slicer",
    question: "Can I use the outputs with an AI assistant?",
    answer:
      "Yes. The bundles and slices are structured JSON designed to fit into an assistant's context, so you can give them to the assistant you already use. PViz itself does not send your results to any AI service.",
    searchText: "llm claude gpt cursor context ai assistant",
  },

  // Privacy & security
  {
    id: "code-executed",
    category: "Privacy & Security",
    question: "Does PViz run my repository's code?",
    answer:
      "No. PViz downloads the repository and reads its source files; it does not execute the repository's code or its git hooks.",
    searchText: "execute run code hooks security",
  },
  {
    id: "who-sees-results",
    category: "Privacy & Security",
    question: "Who can see my analyses?",
    answer: "Only you. Analyses and slices are private to the account that created them.",
    searchText: "private visibility share",
  },

  // Changes
  {
    id: "retired-paid",
    category: "Service Changes",
    question: "What happened to tokens, plans and purchases?",
    answer: (
      <>
        PViz no longer sells tokens or plans; the service is now free with usage limits. If you have a question about a
        past purchase, contact{" "}
        <a href={`mailto:${SUPPORT_EMAIL}`} className={a}>
          {SUPPORT_EMAIL}
        </a>
        .
      </>
    ),
    searchText: "tokens billing pricing purchase refund plan trial credits",
  },
  {
    id: "retired-llm",
    category: "Service Changes",
    question: "What happened to AI reports and questions?",
    answer:
      "The hosted AI report feature was retired. The analysis bundles and slices it was based on are still available, and you can use them with the AI assistant of your choice.",
    searchText: "ai report llm questions gemini retired",
  },
  {
    id: "retired-mcp",
    category: "Service Changes",
    question: "What happened to the MCP integration?",
    answer:
      "The MCP token feature was retired with the free service, and MCP tokens issued earlier no longer work. Download bundles and slices from the analysis page instead.",
    searchText: "mcp model context protocol token integration",
  },

  // Troubleshooting
  {
    id: "repo-not-found",
    category: "Troubleshooting",
    question: "My analysis failed with “repository not found”.",
    answer:
      "Check the owner and name, and that the repository is public. Renamed repositories must be submitted under their current name.",
    searchText: "not found private renamed",
  },
  {
    id: "contact",
    category: "Troubleshooting",
    question: "How do I get help or send feedback?",
    answer: (
      <>
        PVizGenerator is a free project, and feedback, bug reports and suggestions are welcome. Use the{" "}
        <Link href="/contact" className={a}>
          feedback page
        </Link>{" "}
        or email{" "}
        <a href={`mailto:${SUPPORT_EMAIL}`} className={a}>
          {SUPPORT_EMAIL}
        </a>
        . Bug reports and ideas can also go to the project&apos;s{" "}
        <a href={`${OPEN_SOURCE_REPO_URL}/issues`} target="_blank" rel="noopener noreferrer" className={a}>
          issue tracker
        </a>{" "}
        on GitHub; please report a security problem privately, as the repository&apos;s security policy describes.
        Include the analysis ID from the analysis page if your question is about a specific analysis. Replies and
        fixes depend on availability; there are no support hours or guaranteed response times.
      </>
    ),
    searchText: "help support contact email feedback bug suggestion",
  },
];
