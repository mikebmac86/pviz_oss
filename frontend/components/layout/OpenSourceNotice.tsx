// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/OpenSourceNotice.tsx
//
// A dismissible bar at the top of the public pages: PViz is now open source, with a link to the repository.
// Dismissal is remembered in this browser's localStorage. The first render (server and client) shows nothing, so
// the page does not change under a reader who already dismissed it; the bar appears once the browser has been asked.
// Enabled and pointed at the repository by lib/openSource.ts.
"use client";

import { X } from "lucide-react";
import { useSyncExternalStore } from "react";
import { OPEN_SOURCE_NOTICE_ENABLED, OPEN_SOURCE_NOTICE_KEY, OPEN_SOURCE_REPO_URL } from "@/lib/openSource";

const EVENT = "pviz:open-source-notice";

function subscribe(onChange: () => void): () => void {
  window.addEventListener(EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

function dismissed(): boolean {
  try {
    return window.localStorage.getItem(OPEN_SOURCE_NOTICE_KEY) === "1";
  } catch {
    return false; // storage blocked: show the notice, it just comes back on the next page
  }
}

export function OpenSourceNotice() {
  // Server snapshot is "dismissed": nothing is rendered until the client has read the real answer.
  const hidden = useSyncExternalStore(subscribe, dismissed, () => true);
  if (!OPEN_SOURCE_NOTICE_ENABLED || hidden) return null;

  function dismiss() {
    try {
      window.localStorage.setItem(OPEN_SOURCE_NOTICE_KEY, "1");
    } catch {
      /* storage blocked: it will show again on the next page */
    }
    window.dispatchEvent(new Event(EVENT));
  }

  return (
    <div className="border-b border-emerald-500/30 bg-emerald-500/10 text-emerald-100" data-testid="open-source-notice">
      <div className="mx-auto flex max-w-7xl items-center justify-between gap-3 px-4 py-2 text-sm sm:px-6">
        <p>
          <span className="font-medium">PViz is now open source.</span>{" "}
          <a
            href={OPEN_SOURCE_REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-2 hover:text-emerald-50"
          >
            See the code on GitHub
          </a>
          .
        </p>
        <button
          type="button"
          onClick={dismiss}
          aria-label="Dismiss this notice"
          className="shrink-0 rounded p-1 text-emerald-100/80 hover:text-emerald-50 focus-visible:outline-2 focus-visible:outline-emerald-400"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
