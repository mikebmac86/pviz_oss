// SPDX-License-Identifier: AGPL-3.0-only
// app/(auth)/auth/github/callback and app/(auth)/auth/google/callback (components/auth/OAuthCallback.tsx): the
// provider sends the browser back with ?code&state; the page hands both to GET /auth/<provider>/callback (the API
// checks the state cookie, exchanges the code and sets the session cookie) and goes to the dashboard, or explains
// the refusal by its stable code without showing the raw server answer.
import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { json, sentRequests } from "../helpers/api";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push }, params: new URLSearchParams() };
});

vi.mock("next/navigation", () => ({
  useRouter: () => nav.router,
  useSearchParams: () => nav.params,
}));

import GitHubCallbackPage from "@/app/(auth)/auth/github/callback/page";
import GoogleCallbackPage from "@/app/(auth)/auth/google/callback/page";

const CODE = "provider-code-55aa";
const STATE = "state-9c1b";

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  nav.replace.mockReset();
  nav.push.mockReset();
  nav.params = new URLSearchParams({ code: CODE, state: STATE });
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  window.history.replaceState(null, "", `/auth/github/callback?code=${CODE}&state=${STATE}`);
});

const PAGES = [
  ["GitHub", "github", GitHubCallbackPage],
  ["Google", "google", GoogleCallbackPage],
] as const;

describe.each(PAGES)("%s sign-in callback", (label, provider, Page) => {
  it("says it is signing in while the API answers", () => {
    fetchMock.mockReturnValue(new Promise(() => undefined));
    render(<Page />);
    expect(screen.getByRole("status")).toHaveTextContent(`Signing you in with ${label}…`);
  });

  it("hands the code and state to the API, with the session cookie, and goes to the dashboard", async () => {
    fetchMock.mockResolvedValue(json(200, { access_token: "t", token_type: "bearer" }));
    render(<Page />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));

    const [req, ...others] = sentRequests(fetchMock);
    expect(others).toHaveLength(0);
    expect(req.method).toBe("GET");
    const url = new URL(req.url);
    expect(url.pathname).toBe(`/auth/${provider}/callback`);
    expect(url.searchParams.get("code")).toBe(CODE);
    expect(url.searchParams.get("state")).toBe(STATE);
    expect(fetchMock.mock.calls[0][1].credentials).toBe("include");
  });

  it("does not show the code or state on the page", async () => {
    fetchMock.mockResolvedValue(json(200, {}));
    render(<Page />);
    await waitFor(() => expect(nav.replace).toHaveBeenCalled());
    expect(document.body.innerHTML).not.toContain(CODE);
    expect(document.body.innerHTML).not.toContain(STATE);
  });

  it("explains an account conflict, offers contact, and does not sign in", async () => {
    fetchMock.mockResolvedValue(
      json(409, { detail: "This email is linked to another sign-in method.", error: "identity_conflict" }),
    );
    render(<Page />);
    expect(await screen.findByRole("heading", { name: `${label} sign-in did not complete` })).toBeInTheDocument();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("data-error-code", "identity_conflict");
    expect(alert).toHaveTextContent("This sign-in is linked to a different account");
    expect(alert).toHaveTextContent("This email is linked to another sign-in method.");
    expect(screen.getByRole("link", { name: "Contact us" })).toHaveAttribute("href", "/contact");
    expect(screen.getByRole("link", { name: "Back to sign in" })).toHaveAttribute("href", "/login");
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("explains an expired sign-in attempt (state mismatch)", async () => {
    fetchMock.mockResolvedValue(json(400, { detail: "The sign-in attempt expired.", error: "oauth_state_invalid" }));
    render(<Page />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The sign-in attempt expired");
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("never shows the body of a server error", async () => {
    fetchMock.mockResolvedValue(json(502, { detail: "upstream said: Traceback (most recent call last)", error: "oauth_provider_unavailable" }));
    render(<Page />);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The sign-in provider is unavailable");
    expect(alert).not.toHaveTextContent(/traceback/i);
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("says when the server cannot be reached", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    render(<Page />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the server");
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("says the user declined when the provider answers access_denied, without calling the API", async () => {
    // the provider's `error` used to be ignored and the API called with an empty code
    nav.params = new URLSearchParams({ error: "access_denied", error_description: "<b>raw provider text</b>", state: STATE });
    render(<Page />);
    expect(await screen.findByRole("heading", { name: `${label} sign-in did not complete` })).toBeInTheDocument();
    expect(screen.getByText(/was cancelled: access was not granted/)).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain("raw provider text");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("does not call the API when the provider sent the user back without a code", async () => {
    nav.params = new URLSearchParams({ state: STATE });
    render(<Page />);
    expect(await screen.findByText(`${label} did not complete the sign-in. Please try again.`)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(nav.replace).not.toHaveBeenCalled();
  });
});
