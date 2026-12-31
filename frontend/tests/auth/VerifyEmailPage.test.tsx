// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/verify/VerifyEmailPageInner.tsx: the link from the verification email. Signing up asks for an address
// only; the owner of the address chooses the password here. The token from the URL and the password are sent once in
// the body of POST /auth/verify and go nowhere else; the response signs the browser in, and on success the page moves
// on after a short countdown, to a same-site `next` only.
import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiError, json, sentRequests } from "../helpers/api";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push }, params: new URLSearchParams() };
});
const auth = vi.hoisted(() => ({ verifyEmail: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  useSearchParams: () => nav.params,
}));
vi.mock("@/lib/api/auth", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/auth")>()),
  verifyEmail: auth.verifyEmail,
}));

import VerifyEmailPage from "@/app/(auth)/verify/page";

const TOKEN = "verify-token-3f9a2c";
const PASSWORD = "a long chosen passphrase";

/** Let resolved API promises and the effects they trigger run (fake timers do not touch microtasks). */
async function settle() {
  await act(async () => {
    await Promise.resolve();
  });
}

/**
 * Fill the password form the way a person does and submit it. The typing runs on real timers (user-event waits on
 * them); `fakeTimers` switches to fake ones just before the click, so the page's countdown is the fake one.
 */
async function choosePassword(password = PASSWORD, confirm = password, { fakeTimers = false } = {}) {
  const user = userEvent.setup({ delay: null });
  await user.type(screen.getByLabelText(/^password$/i), password);
  await user.type(screen.getByLabelText(/confirm password/i), confirm);
  if (fakeTimers) vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
  fireEvent.click(screen.getByRole("button", { name: /verify email and set password/i }));
}

beforeEach(() => {
  nav.replace.mockReset();
  nav.push.mockReset();
  nav.params = new URLSearchParams();
  auth.verifyEmail.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("without a token", () => {
  it("says the token is missing and calls nothing", () => {
    render(<VerifyEmailPage />);
    expect(screen.getByRole("heading", { name: "Verification failed" })).toBeInTheDocument();
    expect(screen.getByText("Missing verification token.")).toBeInTheDocument();
    expect(auth.verifyEmail).not.toHaveBeenCalled();
  });
});

describe("with a token", () => {
  it("asks for a password and calls nothing until it is sent", () => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    render(<VerifyEmailPage />);
    expect(screen.getByRole("heading", { name: "Choose your password" })).toBeInTheDocument();
    expect(auth.verifyEmail).not.toHaveBeenCalled();                 // opening the link alone verifies nothing
  });

  it("sends the token with the chosen password", async () => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    auth.verifyEmail.mockResolvedValue({ message: "Verified." });
    render(<VerifyEmailPage />);
    await choosePassword();
    expect(auth.verifyEmail).toHaveBeenCalledWith(TOKEN, PASSWORD);
    expect(auth.verifyEmail).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["different passwords", "a long chosen passphrase", "another long passphrase", "Passwords do not match."],
    ["a short password", "short", "short", "Password must be at least 8 characters."],
  ])("refuses %s without calling the API", async (_name, pw, confirm, message) => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    render(<VerifyEmailPage />);
    await choosePassword(pw, confirm);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(auth.verifyEmail).not.toHaveBeenCalled();
  });

  it("confirms with the API's message and goes on after the countdown, signed in", async () => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    auth.verifyEmail.mockResolvedValue({ message: "Your email address is verified." });
    render(<VerifyEmailPage />);
    await choosePassword(PASSWORD, PASSWORD, { fakeTimers: true });
    await settle();
    expect(screen.getByRole("heading", { name: "Email verified!" })).toBeInTheDocument();
    expect(screen.getByText("Your email address is verified.")).toBeInTheDocument();
    expect(screen.getByText(/you are signed in/i)).toBeInTheDocument();
    expect(screen.getByText(/continuing in 3 seconds/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Continue" })).toHaveAttribute("href", "/dashboard");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(screen.getByText(/continuing in 1 second…/i)).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(nav.replace).toHaveBeenCalledWith("/dashboard");
  });

  it("falls back to its own text when the API's answer has no message", async () => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    auth.verifyEmail.mockResolvedValue({ message: "" });
    render(<VerifyEmailPage />);
    await choosePassword();
    expect(await screen.findByText("Your email has been verified and your password is set.")).toBeInTheDocument();
  });

  it("goes on to a same-site next page", async () => {
    nav.params = new URLSearchParams(`token=${TOKEN}&next=/jobs/new`);
    auth.verifyEmail.mockResolvedValue({ message: "Verified." });
    render(<VerifyEmailPage />);
    await choosePassword(PASSWORD, PASSWORD, { fakeTimers: true });
    await settle();
    expect(screen.getByRole("link", { name: "Continue" })).toHaveAttribute("href", "/jobs/new");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000);
    });
    expect(nav.replace).toHaveBeenCalledWith("/jobs/new");
  });

  it.each(["https://evil.example/", "//evil.example/", "/\\evil.example"])(
    "never follows a next parameter to another site (%s)",
    async (next) => {
      nav.params = new URLSearchParams({ token: TOKEN, next });
      auth.verifyEmail.mockResolvedValue({ message: "Verified." });
      render(<VerifyEmailPage />);
      await choosePassword(PASSWORD, PASSWORD, { fakeTimers: true });
      await settle();
      expect(screen.getByRole("link", { name: "Continue" })).toHaveAttribute("href", "/dashboard");
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });
      expect(nav.replace).toHaveBeenCalledWith("/dashboard");
      expect(nav.replace).not.toHaveBeenCalledWith(expect.stringContaining("evil"));
    },
  );

  it.each([
    ["verification_token_invalid", "This verification link is invalid or has already been used."],
    ["verification_token_expired", "This verification link has expired."],
  ])("explains a refused token (%s) and does not move on", async (code, message) => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    auth.verifyEmail.mockRejectedValue(apiError(400, code, message));
    render(<VerifyEmailPage />);
    await choosePassword(PASSWORD, PASSWORD, { fakeTimers: true });
    await settle();
    expect(screen.getByRole("heading", { name: "Verification failed" })).toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Get a new link" })).toHaveAttribute("href", "/signup/verify-pending");
    expect(screen.getByRole("link", { name: "Back to sign in" })).toHaveAttribute("href", "/login");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("stays on the form, link still usable, when the API refuses for another reason", async () => {
    nav.params = new URLSearchParams(`token=${TOKEN}`);
    auth.verifyEmail.mockRejectedValue(apiError(503, "service_unavailable", "The service is temporarily unavailable."));
    render(<VerifyEmailPage />);
    await choosePassword();
    expect(await screen.findByRole("alert")).toHaveTextContent("The service is temporarily unavailable.");
    expect(screen.getByRole("button", { name: /verify email and set password/i })).toBeEnabled();
    expect(screen.queryByRole("heading", { name: "Verification failed" })).not.toBeInTheDocument();
  });
});

describe("the token and the password", () => {
  it("are sent once, in the JSON body of POST /auth/verify, and nowhere else", async () => {
    const real = await vi.importActual<typeof import("@/lib/api/auth")>("@/lib/api/auth");
    auth.verifyEmail.mockImplementation(real.verifyEmail);
    const fetchMock = vi.fn().mockResolvedValue(json(200, { message: "Verified." }));
    vi.stubGlobal("fetch", fetchMock);
    const logs = (["log", "info", "warn", "error", "debug"] as const).map((m) => vi.spyOn(console, m));
    nav.params = new URLSearchParams(`token=${TOKEN}&next=/jobs/new`);

    render(<VerifyEmailPage />);
    await choosePassword();
    expect(await screen.findByRole("heading", { name: "Email verified!" })).toBeInTheDocument();

    const [req, ...others] = sentRequests(fetchMock);
    expect(others).toHaveLength(0);
    expect(req.method).toBe("POST");
    expect(req.url).toMatch(/\/auth\/verify$/);
    expect(req.body).toEqual({ token: TOKEN, password: PASSWORD });
    expect(req.headers.get("Content-Type")).toBe("application/json");

    for (const secret of [TOKEN, PASSWORD]) {
      expect(document.body.innerHTML).not.toContain(secret);
      for (const a of screen.getAllByRole("link")) expect(a.getAttribute("href")).not.toContain(secret);
      for (const spy of logs) expect(JSON.stringify(spy.mock.calls)).not.toContain(secret);
      expect(JSON.stringify({ ...window.localStorage })).not.toContain(secret);
      expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(secret);
    }
  });
});
