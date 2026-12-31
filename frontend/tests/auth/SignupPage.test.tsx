// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/signup/SignupPageInner.tsx: what the sign-up form sends, where it goes next, and what it says for
// each answer of the API (POST /auth/signup, 202 with the same message whether or not the address is taken).
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";
import { CHALLENGE_TOKEN, turnstile } from "../helpers/turnstile";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push }, params: new URLSearchParams() };
});
const auth = vi.hoisted(() => ({
  signup: vi.fn(),
  fetchCurrentUser: vi.fn(),
  getGithubAuthUrl: vi.fn(),
  getGoogleAuthUrl: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  useSearchParams: () => nav.params,
}));
vi.mock("next/image", () => ({
  default: ({ src, alt }: { src: string; alt: string }) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={src} alt={alt} />
  ),
}));
vi.mock("@/lib/api/auth", () => auth);
vi.mock("@/components/auth/TurnstileChallenge", async () => (await import("../helpers/turnstile")).turnstileModule);

import SignupPage from "@/app/(auth)/signup/page";

function anonymous() {
  auth.fetchCurrentUser.mockRejectedValue(apiError(401, "authentication_required", "Please sign in to continue."));
}

async function fillAndSubmit(email = "new@example.com") {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText(/email address/i), email);
  await user.click(screen.getByRole("button", { name: /start analyzing for free/i }));
}

beforeEach(() => {
  nav.replace.mockReset();
  nav.push.mockReset();
  nav.params = new URLSearchParams();
  for (const f of Object.values(auth)) f.mockReset();
  turnstile.clear();
  window.history.replaceState(null, "", "/signup");
});

describe("arriving at the sign-up page", () => {
  it("sends a user who is already signed in on to the page that asked for it", async () => {
    auth.fetchCurrentUser.mockResolvedValue({ id: "u1", is_verified: true });
    nav.params = new URLSearchParams("next=/jobs/42");
    render(<SignupPage />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/jobs/42"));
    expect(auth.fetchCurrentUser).toHaveBeenCalledWith({ noAuthRedirect: true });
  });

  it("never follows a next parameter to another site, also for a signed-in user", async () => {
    auth.fetchCurrentUser.mockResolvedValue({ id: "u1", is_verified: true });
    nav.params = new URLSearchParams("next=//evil.example/steal");
    render(<SignupPage />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
    expect(nav.replace).not.toHaveBeenCalledWith(expect.stringContaining("evil"));
  });

  it("shows the form to an anonymous visitor and stays on the page", async () => {
    anonymous();
    render(<SignupPage />);
    expect(screen.getByRole("heading", { name: "Create your account" })).toBeInTheDocument();
    await waitFor(() => expect(auth.fetchCurrentUser).toHaveBeenCalled());
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it.each([
    ["github_failed", "GitHub sign in failed. Please try again or use email."],
    ["google_failed", "Google sign in failed. Please try again or use email."],
  ])("says why a provider sign-in came back failed (%s)", async (code, text) => {
    anonymous();
    nav.params = new URLSearchParams(`error=${code}`);
    render(<SignupPage />);
    expect(screen.getByRole("alert")).toHaveTextContent(text);
  });

  it("keeps the next parameter on the link to the sign-in page", () => {
    anonymous();
    nav.params = new URLSearchParams("next=/jobs/42?tab=slices");
    render(<SignupPage />);
    expect(screen.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login?next=%2Fjobs%2F42%3Ftab%3Dslices");
  });
});

describe("signing up with email", () => {
  it("asks for no password: it is chosen when the emailed link is opened", async () => {
    anonymous();
    render(<SignupPage />);
    await screen.findByLabelText(/email address/i);
    expect(screen.queryByLabelText(/password/i)).not.toBeInTheDocument();
    expect(screen.getByText(/you choose your password when you open it/i)).toBeInTheDocument();
  });

  it("sends the address only, then asks the user to check their email", async () => {
    anonymous();
    auth.signup.mockResolvedValue({ message: "Check your email." });
    render(<SignupPage />);
    await fillAndSubmit();
    expect(auth.signup).toHaveBeenCalledWith({
      email: "new@example.com",
      turnstile_token: undefined,
    });
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/signup/verify-pending"));
  });

  it("carries the next parameter on to the verification page", async () => {
    anonymous();
    nav.params = new URLSearchParams("next=/jobs/42");
    auth.signup.mockResolvedValue({ message: "Check your email." });
    render(<SignupPage />);
    await fillAndSubmit();
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/signup/verify-pending?next=%2Fjobs%2F42"));
  });

  it("stays on this site when the next parameter points elsewhere", async () => {
    anonymous();
    nav.params = new URLSearchParams("next=https://evil.example/");
    auth.signup.mockResolvedValue({ message: "Check your email." });
    render(<SignupPage />);
    await fillAndSubmit();
    await waitFor(() => expect(nav.replace).toHaveBeenCalledTimes(1));
    // The raw value only travels on as an encoded query value; the verification page checks it again.
    expect(nav.replace.mock.calls[0][0]).toMatch(/^\/signup\/verify-pending(\?|$)/);
  });

  it("shows the API's message for a refused sign-up and stays on the form", async () => {
    anonymous();
    auth.signup.mockRejectedValue(apiError(422, "validation_failed", "That email address is not valid."));
    render(<SignupPage />);
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent("That email address is not valid.");
    expect(nav.replace).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /start analyzing for free/i })).toBeEnabled();
  });

  it("says when to try again after too many sign-ups from the network", async () => {
    anonymous();
    auth.signup.mockRejectedValue(
      apiError(429, "signup_velocity_limited", "Too many new accounts from your network today.", { retryAfter: 7200 }),
    );
    render(<SignupPage />);
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Too many new accounts from your network today. Try again in about 2 hours.",
    );
  });

  it("names the failing service for a 5xx answer instead of showing its body", async () => {
    anonymous();
    auth.signup.mockRejectedValue(apiError(503, "challenge_unavailable", "The service is temporarily unavailable. Please try again shortly."));
    render(<SignupPage />);
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent("The verification service is unavailable.");
  });
});

describe("the verification check", () => {
  it("refuses to submit until the check is solved, then sends its token", async () => {
    anonymous();
    turnstile.enforce();
    auth.signup.mockResolvedValue({ message: "Check your email." });
    render(<SignupPage />);
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Complete the verification check above the button first.");
    expect(auth.signup).not.toHaveBeenCalled();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Solve the verification check" }));
    await user.click(screen.getByRole("button", { name: /start analyzing for free/i }));
    expect(auth.signup).toHaveBeenCalledWith({
      email: "new@example.com",
      turnstile_token: CHALLENGE_TOKEN,
    });
    expect(screen.getByRole("button", { name: "Solve the verification check" })).toHaveAttribute("data-action", "signup");
  });

  it("asks for a fresh check after a refused attempt (a token is single use)", async () => {
    anonymous();
    turnstile.enforce();
    auth.signup.mockRejectedValue(apiError(400, "challenge_failed", "The verification check did not succeed."));
    render(<SignupPage />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Solve the verification check" }));
    await fillAndSubmit();
    expect(await screen.findByRole("alert")).toHaveTextContent("The verification check did not succeed.");
    expect(turnstile.reset).toHaveBeenCalled();
  });

  it("is not shown when the API does not enforce it", () => {
    anonymous();
    render(<SignupPage />);
    expect(screen.queryByRole("button", { name: "Solve the verification check" })).not.toBeInTheDocument();
  });

  it("says so when the check could not be prepared", () => {
    anonymous();
    turnstile.failed = true;
    render(<SignupPage />);
    expect(screen.getByText(/the verification check could not be prepared/i)).toBeInTheDocument();
  });
});

describe("signing up with GitHub or Google", () => {
  it.each([
    ["GitHub", "getGithubAuthUrl" as const],
    ["Google", "getGoogleAuthUrl" as const],
  ])("goes to the authorization address the API returns (%s)", async (label, fn) => {
    anonymous();
    // A same-document address: jsdom performs hash navigation, not cross-site navigation.
    auth[fn].mockResolvedValue(`#${label.toLowerCase()}-authorize`);
    render(<SignupPage />);
    await userEvent.setup().click(screen.getByRole("button", { name: `Continue with ${label}` }));
    await waitFor(() => expect(window.location.hash).toBe(`#${label.toLowerCase()}-authorize`));
    expect(screen.getByRole("button", { name: `Redirecting to ${label}…` })).toBeDisabled();
  });

  it.each([
    ["GitHub", "getGithubAuthUrl" as const],
    ["Google", "getGoogleAuthUrl" as const],
  ])("says so when the provider sign-in cannot start (%s)", async (label, fn) => {
    anonymous();
    auth[fn].mockRejectedValue(apiError(503, "oauth_not_configured", ""));
    render(<SignupPage />);
    await userEvent.setup().click(screen.getByRole("button", { name: `Continue with ${label}` }));
    expect(await screen.findByRole("alert")).toHaveTextContent(`Failed to initiate ${label} sign in. Please try again.`);
    expect(screen.getByRole("button", { name: `Continue with ${label}` })).toBeEnabled();
  });
});
