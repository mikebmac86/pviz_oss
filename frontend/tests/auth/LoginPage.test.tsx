// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/login/LoginPageInner.tsx: what the sign-in form does with each answer of the API.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ replace: vi.fn(), params: new URLSearchParams() }));
const auth = vi.hoisted(() => ({
  login: vi.fn(),
  fetchCurrentUser: vi.fn(),
  getGithubAuthUrl: vi.fn(),
  getGoogleAuthUrl: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => nav.params,
}));
vi.mock("next/image", () => ({
  // a plain <img> without Next's own props
  default: ({ src, alt }: { src: string; alt: string }) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={src} alt={alt} />
  ),
}));
vi.mock("@/lib/api/auth", () => auth);
vi.mock("@/components/auth/TurnstileChallenge", () => ({
  useChallengeConfig: () => ({ config: null, failed: false }),
  TurnstileChallenge: () => <div data-testid="challenge" />,
}));

import { LoginPageInner } from "@/app/(auth)/login/LoginPageInner";

function anonymous() {
  auth.fetchCurrentUser.mockRejectedValue({ status: 401, code: "authentication_required", message: "", extra: {} });
}

async function signIn(email = "dev@example.com", password = "correct horse") {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText(/email/i), email);
  await user.type(screen.getByLabelText(/password/i), password);
  await user.click(screen.getByRole("button", { name: /^sign in$/i }));
}

beforeEach(() => {
  nav.replace.mockReset();
  nav.params = new URLSearchParams();
  for (const f of Object.values(auth)) f.mockReset();
});

describe("arriving at the sign-in page", () => {
  it("sends a user who is already signed in on to the dashboard", async () => {
    auth.fetchCurrentUser.mockResolvedValue({ id: "u1" });
    render(<LoginPageInner />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
    expect(auth.fetchCurrentUser).toHaveBeenCalledWith({ noAuthRedirect: true });
  });

  it("says why a provider sign-in came back failed", async () => {
    anonymous();
    nav.params = new URLSearchParams("error=github_failed");
    render(<LoginPageInner />);
    expect(await screen.findByText("GitHub sign in failed. Please try again or use email.")).toBeInTheDocument();
  });

  it("says why a Google sign-in came back failed, and shows nothing for an unknown error", async () => {
    anonymous();
    nav.params = new URLSearchParams("error=google_failed");
    const { unmount } = render(<LoginPageInner />);
    expect(await screen.findByText("Google sign in failed. Please try again or use email.")).toBeInTheDocument();
    unmount();
    nav.params = new URLSearchParams("error=something_else");
    render(<LoginPageInner />);
    await waitFor(() => expect(auth.fetchCurrentUser).toHaveBeenCalled());
    expect(screen.queryByText(/sign in failed/i)).not.toBeInTheDocument();
  });
});

describe("signing in with email", () => {
  it("signs in and goes to the page that asked for it", async () => {
    anonymous();
    nav.params = new URLSearchParams("next=/jobs/42");
    auth.login.mockResolvedValue({});
    render(<LoginPageInner />);
    await signIn();
    expect(auth.login).toHaveBeenCalledWith({ email: "dev@example.com", password: "correct horse", turnstile_token: undefined });
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/jobs/42"));
  });

  it("never follows a next parameter to another site", async () => {
    anonymous();
    nav.params = new URLSearchParams("next=https://evil.example/");
    auth.login.mockResolvedValue({});
    render(<LoginPageInner />);
    await signIn();
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
    expect(nav.replace).not.toHaveBeenCalledWith(expect.stringContaining("evil"));
  });

  it("shows the API's message for wrong credentials and stays on the form", async () => {
    anonymous();
    auth.login.mockRejectedValue({ status: 401, code: "invalid_credentials", message: "Incorrect email or password.", extra: {} });
    render(<LoginPageInner />);
    await signIn();
    expect(await screen.findByText(/Incorrect email or password\./)).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("tells everyone who is refused that an unopened email link can be requested again", async () => {
    // The same sentence for every wrong answer, so it says nothing about whether the address has an account.
    anonymous();
    auth.login.mockRejectedValue({ status: 401, code: "invalid_credentials", message: "Incorrect email or password.", extra: {} });
    render(<LoginPageInner />);
    await signIn();
    expect(await screen.findByText(/never opened the email link, sign up again with the same address/i)).toBeInTheDocument();
  });

  it("says when to try again after too many attempts", async () => {
    anonymous();
    auth.login.mockRejectedValue({ status: 429, code: "rate_limited", message: "Too many sign-in attempts.", retryAfter: 120, extra: {} });
    render(<LoginPageInner />);
    await signIn();
    expect(await screen.findByText("Too many sign-in attempts. Try again in 2 minutes.")).toBeInTheDocument();
  });

  it("asks for the verification check when the API requires it, and refuses to resubmit without it", async () => {
    anonymous();
    auth.login.mockRejectedValue({ status: 403, code: "challenge_required", message: "", extra: {} });
    render(<LoginPageInner />);
    await signIn();
    expect(await screen.findByText(/complete the verification check, then sign in again/i)).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: /^sign in$/i }));
    expect(await screen.findByText("Complete the verification check, then sign in.")).toBeInTheDocument();
    expect(auth.login).toHaveBeenCalledTimes(1);
  });
});
