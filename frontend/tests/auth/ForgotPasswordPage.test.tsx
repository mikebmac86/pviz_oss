// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/forgot-password/page.tsx: asking for a password-reset email (POST /auth/forgot-password). The page
// confirms in the same words whether or not the address has an account, and sends the Turnstile token when the
// API enforces the check.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";
import { CHALLENGE_TOKEN, turnstile } from "../helpers/turnstile";

const auth = vi.hoisted(() => ({ requestPasswordReset: vi.fn() }));

vi.mock("@/lib/api/auth", () => auth);
vi.mock("@/components/auth/TurnstileChallenge", async () => (await import("../helpers/turnstile")).turnstileModule);

import ForgotPasswordPage from "@/app/(auth)/forgot-password/page";

async function request(email = "someone@example.com") {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email address"), email);
  await user.click(screen.getByRole("button", { name: "Send reset link" }));
}

beforeEach(() => {
  auth.requestPasswordReset.mockReset();
  turnstile.clear();
});

describe("asking for a reset link", () => {
  it("sends the address and confirms without saying whether the account exists", async () => {
    auth.requestPasswordReset.mockResolvedValue({ message: "If an account exists, an email is on its way." });
    render(<ForgotPasswordPage />);
    await request();
    expect(auth.requestPasswordReset).toHaveBeenCalledWith("someone@example.com", undefined);
    expect(await screen.findByText("Request received")).toBeInTheDocument();
    expect(screen.getByText(/if an account exists for/i)).toHaveTextContent(
      "If an account exists for someone@example.com, a password reset link is on its way.",
    );
    expect(screen.queryByLabelText("Email address")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to sign in/i })).toHaveAttribute("href", "/login");
  });

  it("disables the button while the request is in flight", async () => {
    auth.requestPasswordReset.mockReturnValue(new Promise(() => undefined));
    render(<ForgotPasswordPage />);
    await request();
    expect(screen.getByRole("button", { name: /sending link/i })).toBeDisabled();
  });

  it("goes back to the form to try a different address", async () => {
    auth.requestPasswordReset.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordPage />);
    await request();
    await userEvent.setup().click(await screen.findByRole("button", { name: /try a different email/i }));
    expect(screen.getByLabelText("Email address")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send reset link" })).toBeEnabled();
  });

  it("shows the API's message for a refused request and stays on the form", async () => {
    auth.requestPasswordReset.mockRejectedValue(apiError(429, "rate_limited", "Too many reset requests.", { retryAfter: 600 }));
    render(<ForgotPasswordPage />);
    await request();
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many reset requests.");
    expect(screen.queryByText("Request received")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send reset link" })).toBeEnabled();
    // Not asserted: when to try again. The page shows formMessage() only and drops retryAfter / resets_at
    // (forgot-password/page.tsx:35), unlike the sign-in and sign-up forms, which add whenRetry().
  });

  it("names the failing service for a 5xx answer instead of showing its body", async () => {
    auth.requestPasswordReset.mockRejectedValue(apiError(503, "challenge_unavailable", "The service is temporarily unavailable. Please try again shortly."));
    render(<ForgotPasswordPage />);
    await request();
    expect(await screen.findByRole("alert")).toHaveTextContent("The verification service is unavailable.");
  });
});

describe("the verification check", () => {
  it("refuses to send until the check is solved, then sends its token", async () => {
    turnstile.enforce();
    auth.requestPasswordReset.mockResolvedValue({ message: "ok" });
    render(<ForgotPasswordPage />);
    await request();
    expect(await screen.findByRole("alert")).toHaveTextContent("Complete the verification check first.");
    expect(auth.requestPasswordReset).not.toHaveBeenCalled();

    const user = userEvent.setup();
    expect(screen.getByRole("button", { name: "Solve the verification check" })).toHaveAttribute("data-action", "password_reset");
    await user.click(screen.getByRole("button", { name: "Solve the verification check" }));
    await user.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(auth.requestPasswordReset).toHaveBeenCalledWith("someone@example.com", CHALLENGE_TOKEN);
    await waitFor(() => expect(turnstile.reset).toHaveBeenCalled());
  });

  it("asks for a fresh check after a refused attempt (a token is single use)", async () => {
    turnstile.enforce();
    auth.requestPasswordReset.mockRejectedValue(apiError(400, "challenge_failed", "The verification check did not succeed."));
    render(<ForgotPasswordPage />);
    await userEvent.setup().click(screen.getByRole("button", { name: "Solve the verification check" }));
    await request();
    expect(await screen.findByRole("alert")).toHaveTextContent("The verification check did not succeed.");
    expect(turnstile.reset).toHaveBeenCalled();
  });
});
