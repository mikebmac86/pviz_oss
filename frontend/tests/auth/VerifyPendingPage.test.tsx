// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/signup/verify-pending/VerifyPendingPageInner.tsx: the "check your email" page after sign-up.
// A verified user moves on; everyone else can ask for the verification email again (POST /auth/verify/resend).
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push }, params: new URLSearchParams() };
});
const auth = vi.hoisted(() => ({ fetchCurrentUser: vi.fn(), resendVerificationEmail: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  useSearchParams: () => nav.params,
}));
vi.mock("@/lib/api/auth", () => auth);

import VerifyPendingPage from "@/app/(auth)/signup/verify-pending/page";

const unverified = { id: "u1", email: "new@example.com", is_verified: false, is_admin: false, created_at: null };

beforeEach(() => {
  nav.replace.mockReset();
  nav.push.mockReset();
  nav.params = new URLSearchParams();
  for (const f of Object.values(auth)) f.mockReset();
});

describe("checking the account first", () => {
  it("says it is checking until the account status is known", () => {
    auth.fetchCurrentUser.mockReturnValue(new Promise(() => undefined));
    render(<VerifyPendingPage />);
    expect(screen.getByText("Checking account status…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /resend/i })).not.toBeInTheDocument();
    expect(auth.fetchCurrentUser).toHaveBeenCalledWith({ noAuthRedirect: true });
  });

  it("sends an already verified user on to the page that asked for it", async () => {
    auth.fetchCurrentUser.mockResolvedValue({ ...unverified, is_verified: true });
    nav.params = new URLSearchParams("next=/jobs/new");
    render(<VerifyPendingPage />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/jobs/new"));
  });

  it("never follows a next parameter to another site", async () => {
    auth.fetchCurrentUser.mockResolvedValue({ ...unverified, is_verified: true });
    nav.params = new URLSearchParams("next=https://evil.example/");
    render(<VerifyPendingPage />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
    expect(nav.replace).not.toHaveBeenCalledWith(expect.stringContaining("evil"));
  });

  it("shows the instructions to a signed-in user who has not verified yet", async () => {
    auth.fetchCurrentUser.mockResolvedValue(unverified);
    render(<VerifyPendingPage />);
    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resend verification email" })).toBeEnabled();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("shows the instructions to a visitor who is not signed in", async () => {
    auth.fetchCurrentUser.mockRejectedValue(apiError(401, "authentication_required", "Please sign in to continue."));
    render(<VerifyPendingPage />);
    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
    // Not signed in (the usual case now: the password is chosen when the link is opened): resending is signing up again.
    expect(screen.queryByRole("button", { name: /resend/i })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to sign up" })).toHaveAttribute("href", "/signup");
  });

  it("keeps the next parameter on the sign-in link", async () => {
    auth.fetchCurrentUser.mockResolvedValue(unverified);
    nav.params = new URLSearchParams("next=/jobs/42");
    render(<VerifyPendingPage />);
    expect(await screen.findByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login?next=%2Fjobs%2F42");
  });
});

describe("resending the verification email", () => {
  it("asks the API to resend and confirms it", async () => {
    auth.fetchCurrentUser.mockResolvedValue(unverified);
    auth.resendVerificationEmail.mockResolvedValue({ message: "Sent." });
    render(<VerifyPendingPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Resend verification email" }));
    expect(auth.resendVerificationEmail).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/verification email resent successfully/i)).toBeInTheDocument();
  });

  it("disables the button while the request is in flight", async () => {
    auth.fetchCurrentUser.mockResolvedValue(unverified);
    auth.resendVerificationEmail.mockReturnValue(new Promise(() => undefined));
    render(<VerifyPendingPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Resend verification email" }));
    expect(screen.getByRole("button", { name: /sending/i })).toBeDisabled();
  });

  it("shows the API's message when the resend is refused", async () => {
    auth.fetchCurrentUser.mockResolvedValue(unverified);
    auth.resendVerificationEmail.mockRejectedValue(apiError(429, "rate_limited", "Too many verification emails."));
    render(<VerifyPendingPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Resend verification email" }));
    expect(await screen.findByText("Too many verification emails.")).toBeInTheDocument();
    expect(screen.queryByText(/resent successfully/i)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resend verification email" })).toBeEnabled();
    // Not asserted: when to try again. The page shows errMessage() only and drops retryAfter / resets_at
    // (VerifyPendingPageInner.tsx:66), unlike the sign-in and sign-up forms, which add whenRetry().
  });
});
