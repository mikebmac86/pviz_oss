// SPDX-License-Identifier: AGPL-3.0-only
// components/feedback/FeedbackPage.tsx
//
// The feedback / contact page, shared by /contact (public site) and /dashboard/contact (signed-in
// shell). PVizGenerator is a free project: feedback, bug reports and suggestions are welcome,
// but there are no guaranteed replies, response times or fixes, and the page says so.
// Two ways in: the form (server-verified Turnstile, limits and input checks in the API) and a
// plain e-mail link to the configured contact address.
"use client";

import Link from "next/link";
import { useRef, useState, type ChangeEvent, type FormEvent } from "react";
import { Bug, Lightbulb, Mail, MessageSquare } from "lucide-react";
import { TurnstileChallenge, useChallengeConfig, type ChallengeHandle } from "@/components/auth/TurnstileChallenge";
import { errMessage, isApiError } from "@/lib/api/client";
import { formMessage } from "@/lib/api/errors";
import { sendFeedback } from "@/lib/api/feedback";
import { SUPPORT_EMAIL } from "@/lib/faqContent";

const EMPTY = { name: "", email: "", subject: "", message: "", website: "" };

const input =
  "w-full rounded-lg border border-slate-700 bg-slate-950 px-4 py-2.5 text-sm text-slate-50 placeholder-slate-400 focus:border-emerald-500 focus:outline-none focus:ring-1 focus:ring-emerald-500";

export function FeedbackPage({ variant }: { variant: "public" | "app" }) {
  const faqHref = variant === "public" ? "/faq" : "/dashboard/faq";
  const privacyHref = variant === "public" ? "/privacy" : "/dashboard/privacy";
  const [form, setForm] = useState(EMPTY);
  const [status, setStatus] = useState<"idle" | "sending" | "sent" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const [offerEmail, setOfferEmail] = useState(false);
  const { config: challenge } = useChallengeConfig();
  const challengeOn = challenge?.enforced === true;
  const [challengeToken, setChallengeToken] = useState<string | null>(null);
  const challengeRef = useRef<ChallengeHandle>(null);

  function onChange(e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) {
    setForm((f) => ({ ...f, [e.target.name]: e.target.value }));
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (challengeOn && !challengeToken) {
      setStatus("error");
      setError("Complete the verification check above the button first.");
      return;
    }
    setStatus("sending");
    setError(null);
    setOfferEmail(false);
    try {
      await sendFeedback({ ...form, turnstile_token: challengeToken ?? undefined });
      setStatus("sent");
      setForm(EMPTY);
    } catch (err: unknown) {
      setStatus("error");
      if (isApiError(err) && err.fieldErrors?.length) {
        setError(err.fieldErrors.map((f) => f.msg.replace(/^Value error, /, "")).join(" "));
      } else {
        setError((isApiError(err) ? formMessage(err) : errMessage(err)) ?? "The message could not be sent.");
      }
      setOfferEmail(!isApiError(err) || err.status >= 500 || err.code === "rate_limited");
    } finally {
      // A verification token is single use.
      challengeRef.current?.reset();
    }
  }

  return (
    <div className="mx-auto max-w-5xl px-4 py-12 sm:px-6 sm:py-16">
      <header className="mb-10 max-w-3xl">
        <h1 className="mb-4 text-3xl font-bold tracking-tight sm:text-4xl">Feedback and contact</h1>
        <p className="text-lg text-slate-300">
          PVizGenerator is a free project, and feedback is welcome. If you find a bug, have a suggestion, or want to
          share your experience, please get in touch.
        </p>
        <p className="mt-3 text-sm text-slate-400">
          Responses and fixes depend on availability: there are no support hours or guaranteed reply times.
        </p>
      </header>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <section aria-labelledby="feedback-form-title" className="rounded-xl border border-slate-800 bg-slate-900 p-6 sm:p-8">
          <div className="mb-6 flex items-center gap-3">
            <span className="rounded-lg bg-emerald-950/40 p-2.5">
              <MessageSquare aria-hidden className="h-6 w-6 text-emerald-400" />
            </span>
            <h2 id="feedback-form-title" className="text-xl font-semibold">
              Send a message
            </h2>
          </div>

          {status === "sent" ? (
            <div role="status" className="py-6">
              <h3 className="mb-2 text-lg font-semibold text-emerald-300">Thanks, your message was sent.</h3>
              <p className="mb-6 text-sm text-slate-300">
                If it needs an answer, a reply goes to the email address you entered, as time allows.
              </p>
              <button
                type="button"
                onClick={() => setStatus("idle")}
                className="text-sm text-emerald-400 underline underline-offset-4 hover:text-emerald-300"
              >
                Send another message
              </button>
            </div>
          ) : (
            <form onSubmit={onSubmit} className="space-y-5">
              <div className="grid gap-5 sm:grid-cols-2">
                <div>
                  <label htmlFor="fb-name" className="mb-1.5 block text-sm font-medium text-slate-300">
                    Name <span className="text-emerald-400">*</span>
                  </label>
                  <input id="fb-name" name="name" type="text" required maxLength={100} autoComplete="name"
                         value={form.name} onChange={onChange} className={input} />
                </div>
                <div>
                  <label htmlFor="fb-email" className="mb-1.5 block text-sm font-medium text-slate-300">
                    Email <span className="text-emerald-400">*</span>
                  </label>
                  <input id="fb-email" name="email" type="email" required maxLength={320} autoComplete="email"
                         value={form.email} onChange={onChange} className={input} placeholder="you@example.com" />
                </div>
              </div>
              <div>
                <label htmlFor="fb-subject" className="mb-1.5 block text-sm font-medium text-slate-300">
                  Subject
                </label>
                <input id="fb-subject" name="subject" type="text" maxLength={200} value={form.subject}
                       onChange={onChange} className={input} placeholder="Bug, suggestion, question…" />
              </div>
              <div>
                <label htmlFor="fb-message" className="mb-1.5 block text-sm font-medium text-slate-300">
                  Message <span className="text-emerald-400">*</span>
                </label>
                <textarea id="fb-message" name="message" required minLength={10} maxLength={5000} rows={7}
                          aria-describedby="fb-message-hint" value={form.message} onChange={onChange}
                          className={`${input} resize-y`} />
                <p id="fb-message-hint" className="mt-1.5 text-xs text-slate-400">
                  For a bug, include the analysis ID, the repository address and the error message you saw.
                </p>
              </div>
              {/* Hidden from people (and assistive technology); a bot that fills it in is ignored. */}
              <div aria-hidden="true" className="absolute -left-[10000px] h-px w-px overflow-hidden">
                <label htmlFor="fb-website">Leave this field empty</label>
                <input id="fb-website" name="website" type="text" tabIndex={-1} autoComplete="off"
                       value={form.website} onChange={onChange} />
              </div>

              {challengeOn && challenge?.site_key && (
                <TurnstileChallenge ref={challengeRef} siteKey={challenge.site_key} action="feedback" onToken={setChallengeToken} />
              )}

              {status === "error" && error && (
                <div role="alert" className="rounded-lg border border-red-800/50 bg-red-950/30 px-4 py-3 text-sm text-red-300">
                  {error}
                  {offerEmail && (
                    <>
                      {" "}You can also email{" "}
                      <a href={`mailto:${SUPPORT_EMAIL}`} className="underline underline-offset-2">
                        {SUPPORT_EMAIL}
                      </a>
                      .
                    </>
                  )}
                </div>
              )}

              <button
                type="submit"
                disabled={status === "sending"}
                className="w-full rounded-lg bg-emerald-600 px-8 py-3 text-base font-medium text-slate-950 transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {status === "sending" ? "Sending…" : "Send message"}
              </button>
              <p className="text-xs text-slate-400">
                Your name, email address and message are sent to us by email so we can read them and reply if
                needed; the site itself does not keep a copy. See the{" "}
                <Link href={privacyHref} className="text-emerald-400 underline underline-offset-2 hover:text-emerald-300">
                  privacy policy
                </Link>
                .
              </p>
            </form>
          )}
        </section>

        <aside className="space-y-4">
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-6">
            <div className="mb-2 flex items-center gap-2">
              <Mail aria-hidden className="h-5 w-5 text-sky-400" />
              <h2 className="text-base font-semibold">Prefer email?</h2>
            </div>
            <p className="text-sm text-slate-300">
              Write to{" "}
              <a href={`mailto:${SUPPORT_EMAIL}`} className="break-all text-emerald-400 underline underline-offset-2 hover:text-emerald-300">
                {SUPPORT_EMAIL}
              </a>
              .
            </p>
          </div>
          <div className="rounded-xl border border-slate-800 bg-slate-900 p-6">
            <h2 className="mb-3 text-base font-semibold">What helps most</h2>
            <ul className="space-y-3 text-sm text-slate-300">
              <li className="flex gap-2">
                <Bug aria-hidden className="mt-0.5 h-4 w-4 flex-shrink-0 text-amber-300" />
                <span>Bug reports with the steps to reproduce them.</span>
              </li>
              <li className="flex gap-2">
                <Lightbulb aria-hidden className="mt-0.5 h-4 w-4 flex-shrink-0 text-emerald-300" />
                <span>Suggestions, and what you used PVizGenerator for.</span>
              </li>
            </ul>
            <p className="mt-4 text-sm text-slate-400">
              Common questions are answered in the{" "}
              <Link href={faqHref} className="text-emerald-400 underline underline-offset-2 hover:text-emerald-300">
                FAQ
              </Link>
              .
            </p>
          </div>
        </aside>
      </div>
    </div>
  );
}
