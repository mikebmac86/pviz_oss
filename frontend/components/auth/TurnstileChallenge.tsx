// SPDX-License-Identifier: AGPL-3.0-only
// components/auth/TurnstileChallenge.tsx
//
// Cloudflare Turnstile widget for the forms the API protects (sign-up, password reset,
// feedback, and sign-in after repeated failures). The widget only produces a token; the API
// verifies that token with Cloudflare before it acts (backend services/challenge.py), so the
// browser's view of the challenge is never trusted on its own.
//
// Whether a challenge is needed and the public site key come from GET /auth/challenge, so one
// frontend build works with each environment's keys. Tokens are single use and short-lived:
// callers call reset() after every submission, and the widget refreshes an expired token itself.
"use client";

import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import { getChallengeConfig, type ChallengeConfig } from "@/lib/api/auth";
import { currentTheme } from "@/lib/theme";

const SCRIPT_URL =
  process.env.NEXT_PUBLIC_TURNSTILE_SCRIPT_URL || "https://challenges.cloudflare.com/turnstile/v0/api.js";

/** Cloudflare's "flexible" widget is never narrower than 300 px; in a narrower box (a 320 px phone inside a padded
 * card) it spills out and makes the whole page scroll sideways, so the compact widget is used there instead. */
export const FLEXIBLE_MIN_WIDTH = 300;
export function widgetSize(containerWidth: number): "flexible" | "compact" {
  return containerWidth > 0 && containerWidth < FLEXIBLE_MIN_WIDTH ? "compact" : "flexible";
}

type TurnstileOptions = {
  sitekey: string;
  action: string;
  theme: "light" | "dark";
  size: "flexible" | "compact";
  "refresh-expired": "auto";
  callback: (token: string) => void;
  "expired-callback": () => void;
  "error-callback": () => void;
  "timeout-callback": () => void;
};

type TurnstileApi = {
  render: (el: HTMLElement, opts: TurnstileOptions) => string;
  reset: (id: string) => void;
  remove: (id: string) => void;
};

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

let scriptPromise: Promise<TurnstileApi> | null = null;

function loadTurnstile(): Promise<TurnstileApi> {
  if (typeof window !== "undefined" && window.turnstile) return Promise.resolve(window.turnstile);
  if (!scriptPromise) {
    scriptPromise = new Promise<TurnstileApi>((resolve, reject) => {
      const script = document.createElement("script");
      script.src = `${SCRIPT_URL}?render=explicit`;
      script.async = true;
      script.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error("turnstile")));
      script.onerror = () => {
        scriptPromise = null;
        reject(new Error("turnstile"));
      };
      document.head.appendChild(script);
    });
  }
  return scriptPromise;
}

let configPromise: Promise<ChallengeConfig> | null = null;

/** The API's challenge configuration (fetched once per page load). */
export function useChallengeConfig(): { config: ChallengeConfig | null; failed: boolean } {
  const [state, setState] = useState<{ config: ChallengeConfig | null; failed: boolean }>({ config: null, failed: false });
  useEffect(() => {
    let cancelled = false;
    configPromise ??= getChallengeConfig();
    configPromise.then(
      (config) => !cancelled && setState({ config, failed: false }),
      () => {
        configPromise = null;
        if (!cancelled) setState({ config: null, failed: true });
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);
  return state;
}

export interface ChallengeHandle {
  /** Discard the current token and get a new one (tokens are single use). */
  reset: () => void;
}

type Status = "loading" | "waiting" | "ready" | "expired" | "error";

const STATUS_TEXT: Record<Status, string> = {
  loading: "Loading the verification check…",
  waiting: "Complete the verification check to continue.",
  ready: "Verification complete.",
  expired: "The verification expired and is being refreshed.",
  error: "The verification check could not load. Check your connection, reload the page, or try again later.",
};

export function TurnstileChallenge({
  siteKey,
  action,
  onToken,
  ref,
}: {
  siteKey: string;
  action: "signup" | "login" | "password_reset" | "feedback";
  onToken: (token: string | null) => void;
  ref?: Ref<ChallengeHandle>;
}) {
  const container = useRef<HTMLDivElement>(null);
  const widget = useRef<{ api: TurnstileApi; id: string } | null>(null);
  const tokenCallback = useRef(onToken);
  const [status, setStatus] = useState<Status>("loading");

  useEffect(() => {
    tokenCallback.current = onToken;
  }, [onToken]);

  useImperativeHandle(ref, () => ({
    reset: () => {
      tokenCallback.current(null);
      if (widget.current) {
        setStatus("waiting");
        widget.current.api.reset(widget.current.id);
      }
    },
  }));

  useEffect(() => {
    let cancelled = false;
    loadTurnstile().then(
      (api) => {
        if (cancelled || !container.current) return;
        const id = api.render(container.current, {
          sitekey: siteKey,
          action,
          theme: currentTheme(),
          size: widgetSize(container.current.clientWidth),
          "refresh-expired": "auto",
          callback: (token) => {
            setStatus("ready");
            tokenCallback.current(token);
          },
          "expired-callback": () => {
            setStatus("expired");
            tokenCallback.current(null);
          },
          "error-callback": () => {
            setStatus("error");
            tokenCallback.current(null);
          },
          "timeout-callback": () => {
            setStatus("waiting");
            tokenCallback.current(null);
          },
        });
        widget.current = { api, id };
        setStatus("waiting");
      },
      () => !cancelled && setStatus("error"),
    );
    return () => {
      cancelled = true;
      if (widget.current) {
        widget.current.api.remove(widget.current.id);
        widget.current = null;
      }
    };
  }, [siteKey, action]);

  return (
    <div role="group" aria-label="Verification check" className="space-y-2">
      {/* Fixed height: the widget appears without moving the form (no layout shift). */}
      <div ref={container} className="min-h-[65px] w-full" data-testid="turnstile-container" />
      <p
        aria-live="polite"
        className={`text-xs ${status === "error" ? "text-red-400" : status === "ready" ? "text-emerald-400" : "text-slate-400"}`}
      >
        {STATUS_TEXT[status]}
      </p>
    </div>
  );
}
