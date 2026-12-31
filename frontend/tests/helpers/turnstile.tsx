// SPDX-License-Identifier: AGPL-3.0-only
// A stand-in for components/auth/TurnstileChallenge: the test decides whether the API enforces the check, a
// button "solves" it (hands the page a token), and reset() calls are recorded (a token is single use).
//
// Use it with:
//   vi.mock("@/components/auth/TurnstileChallenge", async () => (await import("../helpers/turnstile")).turnstileModule);
import { useImperativeHandle, type Ref } from "react";
import { vi } from "vitest";

import type { ChallengeConfig } from "@/lib/api/auth";

export const CHALLENGE_TOKEN = "turnstile-token-1";

export const turnstile = {
  config: null as ChallengeConfig | null,
  failed: false,
  reset: vi.fn(),
  /** The API enforces the check (GET /auth/challenge said so). */
  enforce() {
    turnstile.config = { provider: "turnstile", enforced: true, site_key: "site-key", actions: {} };
  },
  clear() {
    turnstile.config = null;
    turnstile.failed = false;
    turnstile.reset.mockReset();
  },
};

function MockTurnstile({
  onToken,
  action,
  ref,
}: {
  onToken: (token: string | null) => void;
  action: string;
  siteKey: string;
  ref?: Ref<{ reset: () => void }>;
}) {
  useImperativeHandle(ref, () => ({ reset: turnstile.reset }));
  return (
    <button type="button" data-action={action} onClick={() => onToken(CHALLENGE_TOKEN)}>
      Solve the verification check
    </button>
  );
}

export const turnstileModule = {
  useChallengeConfig: () => ({ config: turnstile.config, failed: turnstile.failed }),
  TurnstileChallenge: MockTurnstile,
};
