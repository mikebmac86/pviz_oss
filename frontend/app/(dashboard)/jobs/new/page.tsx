// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/new/page.tsx — submit a repository from GitHub, GitLab.com or Bitbucket Cloud, public or private
// (POST /jobs/github for GitHub, POST /jobs/repo for the others).
"use client";

import { FileJson, FolderGit2, GitBranch, Github, Gitlab, Info, Loader2, Lock, Scissors } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { type ApiError, isApiError } from "@/lib/api/client";
import { createRepoJob, formatBytes } from "@/lib/api/jobs";
import { analysesAvailable, getUsage, slocLimitSummary, type Usage } from "@/lib/api/usage";
import { useSubmissionKey } from "@/lib/idempotency";
import { PROVIDERS, PROVIDER_ORDER, providerOfAddress, type ProviderKey } from "@/lib/providers";

/** Errors after which the same submission intent may be retried with the same key. */
const RETRY_SAME_KEY = new Set(["network_error", "timeout", "idempotency_conflict"]);

export default function NewAnalysisPage() {
  return (
    <Suspense fallback={null}>
      <NewAnalysisForm />
    </Suspense>
  );
}

function NewAnalysisForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [repo, setRepo] = useState(params.get("repo") ?? "");
  const [branch, setBranch] = useState(params.get("branch") ?? "");
  // Where the repository is hosted. A pasted address names its own host, which wins over this choice.
  const [chosen, setChosen] = useState<ProviderKey>("github");
  const provider = providerOfAddress(repo) ?? chosen;
  const info = PROVIDERS[provider];
  // A private repository needs an access token. It lives only in this component's state: it is sent once
  // in the request body, never stored (no localStorage, no URL, no idempotency key) and cleared on success.
  const [isPrivate, setIsPrivate] = useState(false);
  const [token, setToken] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [usageError, setUsageError] = useState(false);
  const { keyFor, reset } = useSubmissionKey();
  const inFlight = useRef(false); // synchronous guard: a double click never sends twice

  useEffect(() => {
    getUsage()
      .then(setUsage)
      .catch(() => setUsageError(true));
  }, []);

  async function submit(e?: FormEvent) {
    e?.preventDefault();
    if (inFlight.current || !repo.trim()) return;
    inFlight.current = true;
    setSubmitting(true);
    setError(null);
    const key = keyFor(`${provider}\n${repo.trim()}\n${branch.trim()}\n${isPrivate ? "private" : "public"}`);
    try {
      const { job, replayed } = await createRepoJob({
        provider,
        repo,
        branch,
        accessToken: isPrivate ? token : undefined,
        idempotencyKey: key,
      });
      setToken("");
      reset();
      const outcome = replayed ? "replayed" : job.dispatch;
      router.push(`/jobs/${job.id}?submitted=${outcome}`);
      return; // keep the button disabled while navigating
    } catch (err) {
      const apiErr: ApiError = isApiError(err)
        ? err
        : { status: 0, code: "network_error", message: "The submission could not be sent.", extra: {} };
      if (!RETRY_SAME_KEY.has(apiErr.code) && apiErr.status < 500) reset(); // a definitive answer ends the intent
      setError(apiErr);
      if (apiErr.code === "quota_exhausted" || apiErr.code === "concurrency_limit") {
        getUsage().then(setUsage).catch(() => undefined);
      }
    }
    inFlight.current = false;
    setSubmitting(false);
  }

  const paused = usage && !usage.service.submissions_enabled;
  const available = usage ? analysesAvailable(usage) : null;
  const sameKeyRetry = error && (RETRY_SAME_KEY.has(error.code) || error.status >= 500);

  return (
    <div className="mx-auto max-w-3xl space-y-6">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight text-slate-50">Analyze a repository</h2>
        <p className="mt-2 text-slate-300">
          Public or private, on GitHub, GitLab.com or Bitbucket Cloud. PViz clones the repository, maps its code structure, and produces downloadable analysis bundles you can
          slice into focused views. The service is free with an account, within the usage limits shown below.
        </p>
      </div>

      <form onSubmit={submit} className="space-y-5 rounded-2xl border border-slate-800 bg-slate-900/60 p-5 sm:p-6" noValidate>
        <fieldset>
          <legend className="block text-sm font-medium text-slate-200">Hosted on</legend>
          <div className="mt-1.5 inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5" role="radiogroup" aria-label="Hosted on">
            {PROVIDER_ORDER.map((k) => (
              <label
                key={k}
                className={`cursor-pointer rounded-md px-3 py-1.5 text-sm transition-colors focus-within:ring-2 focus-within:ring-emerald-500/40 ${
                  provider === k ? "bg-emerald-600 font-medium text-slate-950" : "text-slate-300 hover:text-slate-50"
                }`}
              >
                <input
                  type="radio"
                  name="provider"
                  value={k}
                  checked={provider === k}
                  onChange={() => setChosen(k)}
                  className="sr-only"
                />
                {PROVIDERS[k].label}
              </label>
            ))}
          </div>
        </fieldset>

        <div>
          <label htmlFor="repo" className="block text-sm font-medium text-slate-200">
            Repository
          </label>
          <div className="relative mt-1.5">
            {/* the host's own mark where the icon set has one; Bitbucket gets a neutral repository icon */}
            {provider === "gitlab" ? (
              <Gitlab aria-hidden className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            ) : provider === "bitbucket" ? (
              <FolderGit2 aria-hidden className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            ) : (
              <Github aria-hidden className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            )}
            <input
              id="repo"
              name="repo"
              required
              autoComplete="off"
              spellCheck={false}
              inputMode="url"
              value={repo}
              onChange={(e) => setRepo(e.target.value)}
              placeholder={info.repoPlaceholder}
              aria-describedby="repo-help"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2.5 pl-9 pr-3 text-slate-100 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
            />
          </div>
          <p id="repo-help" className="mt-1.5 text-xs text-slate-400">
            Public repositories need nothing else. For a private repository, tick the box below and add a {info.label}{" "}
            access token with read access.
          </p>
        </div>

        <div>
          <label htmlFor="branch" className="block text-sm font-medium text-slate-200">
            Branch, tag or commit <span className="font-normal text-slate-400">(optional)</span>
          </label>
          <div className="relative mt-1.5">
            <GitBranch aria-hidden className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              id="branch"
              name="branch"
              autoComplete="off"
              spellCheck={false}
              value={branch}
              onChange={(e) => setBranch(e.target.value)}
              placeholder="default branch"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2.5 pl-9 pr-3 text-slate-100 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
            />
          </div>
        </div>

        <div className="rounded-lg border border-slate-800 bg-slate-950/40 p-4">
          <label className="flex items-start gap-3 text-sm text-slate-200">
            <input
              type="checkbox"
              checked={isPrivate}
              onChange={(e) => {
                setIsPrivate(e.target.checked);
                if (!e.target.checked) setToken("");
              }}
              className="mt-0.5 h-4 w-4 rounded border-slate-600 bg-slate-950 text-emerald-500 focus:ring-emerald-500/40"
            />
            <span>
              <span className="inline-flex items-center gap-1.5 font-medium">
                <Lock aria-hidden className="h-3.5 w-3.5 text-emerald-400" />
                This is a private repository
              </span>
              <span className="mt-0.5 block text-xs font-normal text-slate-400">
                Adds a {info.label} access token so PViz can read it.
              </span>
            </span>
          </label>

          {isPrivate && (
            <div className="mt-4 space-y-3">
              <div>
                <label htmlFor="github_token" className="block text-sm font-medium text-slate-200">
                  {info.label} access token
                </label>
                <input
                  id="github_token"
                  name="github_token"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  data-1p-ignore
                  data-lpignore="true"
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                  placeholder={info.tokenPlaceholder}
                  aria-describedby="token-help"
                  className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 font-mono text-sm text-slate-100 placeholder:text-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
                />
              </div>
              <div id="token-help" className="space-y-2 text-xs leading-relaxed text-slate-400">
                <p>
                  Create a{" "}
                  <a
                    href={info.tokenUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-emerald-300 underline underline-offset-4 hover:no-underline"
                  >
                    {info.tokenLinkText}
                  </a>{" "}
                  {info.tokenAdvice}
                </p>
                <p>
                  PViz uses the token only to download this repository for this analysis. It is sent once over HTTPS, kept
                  encrypted for a few hours at most, deleted when the analysis ends, and never stored in our database, logs or
                  your browser.
                </p>
              </div>
            </div>
          )}
        </div>

        {error && <ApiErrorPanel error={error} onRetry={sameKeyRetry ? () => void submit() : undefined} />}

        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          {/* The paused notice sits here, not above the form, so it does not push the form down when usage loads. */}
          <p className={`text-sm ${paused && !submitting ? "text-amber-200" : "text-xs text-slate-400"}`} aria-live="polite">
            {submitting
              ? "Submitting…"
              : sameKeyRetry
                ? "Trying again resends the same submission; it cannot create a duplicate analysis."
                : paused
                  ? "New analyses are paused at the moment. Existing results stay available. Please try again later."
                  : ""}
          </p>
          <button
            type="submit"
            disabled={submitting || !repo.trim() || (isPrivate && !token.trim()) || !!paused}
            className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-emerald-600 px-5 py-2.5 font-medium text-slate-950 transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
          >
            {submitting && <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" />}
            {submitting ? "Submitting" : "Start analysis"}
          </button>
        </div>
      </form>

      <section aria-labelledby="limits-title" className="rounded-2xl border border-slate-800 bg-slate-900/40 p-5 sm:p-6">
        <h3 id="limits-title" className="flex items-center gap-2 text-base font-semibold text-slate-100">
          <Info aria-hidden className="h-4 w-4 text-emerald-400" />
          Your limits
        </h3>
        {usageError ? (
          <p className="mt-3 text-sm text-slate-400">Your limits could not be loaded. Submissions are still checked against them.</p>
        ) : (
          // While loading, the same six cells show a placeholder value, so nothing below moves when usage arrives.
          <dl className="mt-4 grid grid-cols-1 gap-3 text-sm sm:grid-cols-2" aria-busy={!usage}>
            <Limit label="Analyses you can start now" value={usage ? String(available) : null} />
            <Limit
              label="Analyses in the last 24 hours"
              value={usage ? `${usage.analyses.last_24h.used} of ${usage.analyses.last_24h.limit ?? "—"}` : null}
            />
            <Limit label="Largest repository: lines of code" value={usage ? slocLimitSummary(usage) : null} />
            <Limit label="Largest repository: source files" value={usage ? usage.limits.max_files.toLocaleString() : null} />
            <Limit
              label="Largest repository: checkout size"
              value={usage ? formatBytes(usage.limits.max_repo_bytes) : null}
            />
            <Limit label="Analyses at the same time" value={usage ? String(usage.analyses.concurrent_limit) : null} />
          </dl>
        )}
        <p className="mt-4 text-sm text-slate-400">
          Repositories over a limit are refused after download and do not count against your allowance.{" "}
          <Link href="/usage" className="text-emerald-300 underline underline-offset-4 hover:no-underline">
            Usage details
          </Link>
        </p>
      </section>

      <section aria-labelledby="output-title" className="rounded-2xl border border-slate-800 bg-slate-900/40 p-5 sm:p-6">
        <h3 id="output-title" className="text-base font-semibold text-slate-100">What you get</h3>
        <ul className="mt-4 space-y-3 text-sm text-slate-300">
          <li className="flex gap-3">
            <FileJson aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <span>A structured analysis bundle (dependency graph, call graph, links between services, metrics, cycles, coupling, language facts, and your architecture rules&apos; results when the repository has a <code>.pviz/rules.yml</code>) as JSON.</span>
          </li>
          <li className="flex gap-3">
            <Scissors aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <span>Access to the slicer: focused views such as hubs, blast radius, cycles, frameworks and tests.</span>
          </li>
        </ul>
        <p className="mt-4 text-xs text-slate-400">
          Results (including those of a private repository) are kept for a limited time, visible only to your account, and
          then deleted; download what you need.
        </p>
      </section>
    </div>
  );
}

function Limit({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-3">
      <dt className="text-slate-400">{label}</dt>
      <dd className="mt-1 text-lg font-semibold text-slate-100">
        {value ?? (
          <span className="flex h-7 items-center">
            <span className="sr-only">Loading</span>
            <span aria-hidden className="h-4 w-16 rounded bg-slate-800" />
          </span>
        )}
      </dd>
    </div>
  );
}
