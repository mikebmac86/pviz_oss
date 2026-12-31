// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/reset-password/ResetPasswordPageInner.tsx: the link from the password-reset email. The form checks
// the new password locally, sends it with the token from the URL in the body of POST /auth/reset-password, and
// sends the user to sign in again (the API ends every session).
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiError, json, sentRequests } from "../helpers/api";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push }, params: new URLSearchParams() };
});
const auth = vi.hoisted(() => ({ resetPassword: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  useSearchParams: () => nav.params,
}));
vi.mock("@/lib/api/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/auth")>()),
  resetPassword: auth.resetPassword,
}));

import ResetPasswordPage from "@/app/(auth)/reset-password/page";

const TOKEN = "reset-token-7d1e44";
const NEW_PASSWORD = "a brand new passphrase";

async function fill(password: string, confirm: string) {
  const user = userEvent.setup({ delay: null });
  await user.type(screen.getByLabelText("New password"), password);
  await user.type(screen.getByLabelText("Confirm password"), confirm);
  await user.click(screen.getByRole("button", { name: "Reset password" }));
}

beforeEach(() => {
  nav.replace.mockReset();
  nav.push.mockReset();
  nav.params = new URLSearchParams(`token=${TOKEN}`);
  auth.resetPassword.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("without a token", () => {
  it("says the link is invalid and offers a new one instead of the form", () => {
    nav.params = new URLSearchParams();
    render(<ResetPasswordPage />);
    expect(screen.getByRole("heading", { name: "Invalid reset link" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Request new reset link" })).toHaveAttribute("href", "/forgot-password");
    expect(screen.queryByLabelText("New password")).not.toBeInTheDocument();
  });
});

describe("checking the new password before sending it", () => {
  it("refuses two different passwords", async () => {
    render(<ResetPasswordPage />);
    await fill(NEW_PASSWORD, `${NEW_PASSWORD}!`);
    expect(screen.getByText("Passwords do not match.")).toBeInTheDocument();
    expect(auth.resetPassword).not.toHaveBeenCalled();
  });

  it("refuses a password shorter than 8 characters", async () => {
    render(<ResetPasswordPage />);
    await fill("short", "short");
    expect(screen.getByText("Password must be at least 8 characters.")).toBeInTheDocument();
    expect(auth.resetPassword).not.toHaveBeenCalled();
  });
});

describe("resetting the password", () => {
  it("sends the token and the new password, confirms, and goes to sign-in after 3 seconds", async () => {
    // The form is filled and submitted with real timers (user-event needs them; installing fake timers first made
    // this test hang), with the request held open; fake timers go in before it succeeds, so the page's 3-second
    // redirect timer starts under them.
    let succeed: (value: { message: string }) => void = () => undefined;
    auth.resetPassword.mockReturnValue(new Promise((resolve) => { succeed = resolve; }));
    render(<ResetPasswordPage />);
    await fill(NEW_PASSWORD, NEW_PASSWORD);
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
    await act(async () => {
      succeed({ message: "Password updated." });
      await Promise.resolve();
    });
    expect(auth.resetPassword).toHaveBeenCalledWith(TOKEN, NEW_PASSWORD);
    expect(screen.getByRole("heading", { name: "Password updated!" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Continue to sign in" })).toHaveAttribute("href", "/login");
    expect(nav.replace).not.toHaveBeenCalled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(nav.replace).toHaveBeenCalledWith("/login");
  });

  it("disables the button while the request is in flight", async () => {
    auth.resetPassword.mockReturnValue(new Promise(() => undefined));
    render(<ResetPasswordPage />);
    await fill(NEW_PASSWORD, NEW_PASSWORD);
    expect(screen.getByRole("button", { name: /updating password/i })).toBeDisabled();
  });

  it.each([
    ["reset_token_invalid", "This reset link is invalid or has already been used."],
    ["reset_token_expired", "This reset link has expired."],
  ])("shows the API's message for a refused token (%s) and stays on the form", async (code, message) => {
    auth.resetPassword.mockRejectedValue(apiError(400, code, message));
    render(<ResetPasswordPage />);
    await fill(NEW_PASSWORD, NEW_PASSWORD);
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reset password" })).toBeEnabled();
    expect(nav.replace).not.toHaveBeenCalled();
    // Not asserted: a way to request a new link from this state. For an invalid or expired token the page
    // shows only the message (ResetPasswordPageInner.tsx:74, rendered at :175-179), although the only
    // recovery is a new reset email; the missing-token state links to /forgot-password, this one does not.
  });
});

describe("the token", () => {
  it("is sent once, in the JSON body of POST /auth/reset-password, and nowhere else", async () => {
    const real = await vi.importActual<typeof import("@/lib/api/auth")>("@/lib/api/auth");
    auth.resetPassword.mockImplementation(real.resetPassword);
    const fetchMock = vi.fn().mockResolvedValue(json(200, { message: "Password updated." }));
    vi.stubGlobal("fetch", fetchMock);
    const logs = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m));

    render(<ResetPasswordPage />);
    await fill(NEW_PASSWORD, NEW_PASSWORD);
    expect(await screen.findByRole("heading", { name: "Password updated!" })).toBeInTheDocument();

    const [req, ...others] = sentRequests(fetchMock);
    expect(others).toHaveLength(0);
    expect(req.method).toBe("POST");
    expect(req.url).toMatch(/\/auth\/reset-password$/);
    expect(req.body).toEqual({ token: TOKEN, new_password: NEW_PASSWORD });

    const html = document.body.innerHTML;
    expect(html).not.toContain(TOKEN);
    expect(html).not.toContain(NEW_PASSWORD);
    for (const spy of logs) {
      const logged = JSON.stringify(spy.mock.calls);
      expect(logged).not.toContain(TOKEN);
      expect(logged).not.toContain(NEW_PASSWORD);
    }
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toContain(TOKEN);
  });
});
