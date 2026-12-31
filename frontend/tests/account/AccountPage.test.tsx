// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/account/page.tsx: profile and verification state (GET /auth/me), resending the verification
// email, changing the password (POST /auth/change-password) and signing out everywhere (POST /auth/logout).
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiError } from "../helpers/api";
import type { CurrentUser } from "@/lib/api/auth";

// One router object for every render, as in Next (pages list it as an effect dependency).
const nav = vi.hoisted(() => {
  const replace = vi.fn();
  const push = vi.fn();
  return { replace, push, router: { replace, push } };
});
const auth = vi.hoisted(() => ({
  fetchCurrentUser: vi.fn(),
  resendVerificationEmail: vi.fn(),
  changePassword: vi.fn(),
  logout: vi.fn(),
}));

vi.mock("next/navigation", () => ({ useRouter: () => nav.router }));
vi.mock("@/lib/api/auth", () => auth);

import AccountPage from "@/app/(dashboard)/account/page";

function user(over: Partial<CurrentUser> = {}): CurrentUser {
  return { id: "u1", email: "dev@example.com", is_verified: true, is_admin: false, created_at: "2026-01-15T09:00:00Z", ...over };
}

async function shown(u: CurrentUser) {
  auth.fetchCurrentUser.mockResolvedValue(u);
  render(<AccountPage />);
  await screen.findByRole("heading", { name: "Profile" });
}

const passwordForm = () => screen.getByRole("heading", { name: "Change password" }).closest("section") as HTMLElement;

async function changePassword(current: string, next: string, confirm: string) {
  const u = userEvent.setup();
  const form = within(passwordForm());
  await u.type(form.getByLabelText("Current password"), current);
  await u.type(form.getByLabelText("New password"), next);
  await u.type(form.getByLabelText("Confirm new password"), confirm);
  await u.click(form.getByRole("button", { name: "Change password" }));
}

beforeEach(() => {
  nav.push.mockReset();
  for (const f of Object.values(auth)) f.mockReset();
});

describe("loading the account", () => {
  it("says it is loading", () => {
    auth.fetchCurrentUser.mockReturnValue(new Promise(() => undefined));
    render(<AccountPage />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading account…");
  });

  it("explains a failed load", async () => {
    auth.fetchCurrentUser.mockRejectedValue(apiError(503, "http_503", "The service is temporarily unavailable."));
    render(<AccountPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong");
    expect(screen.queryByRole("heading", { name: "Profile" })).not.toBeInTheDocument();
  });

  it("shows the address, a verified state and the member-since date", async () => {
    await shown(user());
    expect(screen.getByText("dev@example.com")).toBeInTheDocument();
    expect(screen.getByText("Verified")).toBeInTheDocument();
    expect(screen.getByText("Member since")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /resend verification email/i })).not.toBeInTheDocument();
  });

  it("leaves out the member-since date when the API has none", async () => {
    await shown(user({ created_at: null }));
    expect(screen.queryByText("Member since")).not.toBeInTheDocument();
  });
});

describe("email verification", () => {
  it("shows an unverified address and resends the verification email once", async () => {
    await shown(user({ is_verified: false }));
    expect(screen.getByText("Not verified")).toBeInTheDocument();
    auth.resendVerificationEmail.mockResolvedValue({ message: "Sent." });
    await userEvent.setup().click(screen.getByRole("button", { name: "Resend verification email" }));
    expect(await screen.findByRole("button", { name: "Verification email sent" })).toBeDisabled();
    expect(auth.resendVerificationEmail).toHaveBeenCalledTimes(1);
  });

  it("explains a refused resend and lets the user try again", async () => {
    await shown(user({ is_verified: false }));
    auth.resendVerificationEmail.mockRejectedValue(
      apiError(429, "rate_limited", "Too many verification emails.", { retryAfter: 300 }),
    );
    await userEvent.setup().click(screen.getByRole("button", { name: "Resend verification email" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Too many requests");
    expect(alert).toHaveTextContent("Too many verification emails.");
    expect(alert).toHaveTextContent("Try again in 5 minutes.");
    expect(screen.getByRole("button", { name: "Resend verification email" })).toBeEnabled();
  });
});

describe("changing the password", () => {
  it("cannot be submitted before the current and new password are filled in", async () => {
    await shown(user());
    expect(within(passwordForm()).getByRole("button", { name: "Change password" })).toBeDisabled();
  });

  it("refuses a new password shorter than 8 characters without calling the API", async () => {
    await shown(user());
    await changePassword("old password", "short", "short");
    expect(within(passwordForm()).getByRole("alert")).toHaveTextContent("The new password must have at least 8 characters.");
    expect(auth.changePassword).not.toHaveBeenCalled();
  });

  it("refuses two different new passwords without calling the API", async () => {
    await shown(user());
    await changePassword("old password", "new password 1", "new password 2");
    expect(within(passwordForm()).getByRole("alert")).toHaveTextContent("The new passwords do not match.");
    expect(auth.changePassword).not.toHaveBeenCalled();
  });

  it("sends the current and new password, confirms and empties the fields", async () => {
    await shown(user());
    auth.changePassword.mockResolvedValue({ access_token: "t", token_type: "bearer" });
    await changePassword("old password", "new password 1", "new password 1");
    expect(auth.changePassword).toHaveBeenCalledWith("old password", "new password 1");
    expect(await within(passwordForm()).findByRole("status")).toHaveTextContent(
      "Password changed. Other sessions were signed out.",
    );
    const form = within(passwordForm());
    expect(form.getByLabelText("Current password")).toHaveValue("");
    expect(form.getByLabelText("New password")).toHaveValue("");
    expect(form.getByLabelText("Confirm new password")).toHaveValue("");
    expect(nav.push).not.toHaveBeenCalled();
  });

  it("explains a wrong current password and keeps the user signed in here", async () => {
    await shown(user());
    auth.changePassword.mockRejectedValue(apiError(403, "invalid_credentials", "The current password is incorrect."));
    await changePassword("wrong password", "new password 1", "new password 1");
    const alert = await within(passwordForm()).findByRole("alert");
    expect(alert).toHaveTextContent("Incorrect email or password");
    expect(alert).toHaveTextContent("The current password is incorrect.");
    expect(within(passwordForm()).queryByRole("status")).not.toBeInTheDocument();
    expect(within(passwordForm()).getByLabelText("Current password")).toHaveValue("wrong password");
  });

  it("disables the button while the request is in flight", async () => {
    await shown(user());
    auth.changePassword.mockReturnValue(new Promise(() => undefined));
    await changePassword("old password", "new password 1", "new password 1");
    expect(within(passwordForm()).getByRole("button", { name: "Change password" })).toBeDisabled();
  });
});

describe("signing out", () => {
  it("ends every session, then goes to the sign-in page", async () => {
    await shown(user());
    let answer!: (v: { message: string }) => void;
    auth.logout.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    await userEvent.setup().click(screen.getByRole("button", { name: "Sign out everywhere" }));
    expect(auth.logout).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Sign out everywhere" })).toBeDisabled();
    expect(nav.push).not.toHaveBeenCalled(); // not before the API confirmed

    answer({ message: "Signed out." });
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/login"));
  });

  it.each([
    ["a server error", apiError(503, "http_503", "The service is temporarily unavailable.")],
    ["no answer", apiError(0, "network_error", "Could not reach the server.")],
  ])("stays on the page and says the sessions are still open after %s", async (_what, failure) => {
    // a failed sign-out used to be unhandled and still went to /login, as if every session had ended
    await shown(user());
    auth.logout.mockRejectedValue(failure);
    await userEvent.setup().click(screen.getByRole("button", { name: "Sign out everywhere" }));
    expect(await screen.findByText(/you are still signed in/i)).toBeInTheDocument();
    expect(nav.push).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Sign out everywhere" })).toBeEnabled();
  });

  it("goes to the sign-in page when the session had already ended (401)", async () => {
    await shown(user());
    auth.logout.mockRejectedValue(apiError(401, "not_authenticated", "Not signed in."));
    await userEvent.setup().click(screen.getByRole("button", { name: "Sign out everywhere" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/login"));
  });
});
