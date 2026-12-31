// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/auth.ts — authentication and account calls (API contract v2).
import { apiFetch } from "@/lib/api/client";

export interface LoginPayload {
  email: string;
  password: string;
  /** Cloudflare Turnstile token, when the server requires a challenge (verified by the API). */
  turnstile_token?: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string; // "bearer"
}

/** GET /auth/me (v2): no plan, tokens or trial state. */
export interface CurrentUser {
  id: string;
  email: string;
  is_verified: boolean;
  is_admin: boolean;
  created_at: string | null;
}

export interface StatusMessage {
  message: string;
}

/** GET /auth/challenge: whether the API enforces Turnstile, and the public site key. */
export interface ChallengeConfig {
  provider: "turnstile";
  enforced: boolean;
  site_key: string | null;
  actions: Record<string, boolean | string>;
}

export async function getChallengeConfig(): Promise<ChallengeConfig> {
  return apiFetch<ChallengeConfig>({ path: "/auth/challenge", method: "GET", noAuthRedirect: true });
}

/** Sign in; the API also sets the HttpOnly session cookie that every later call uses. */
export async function login(payload: LoginPayload): Promise<TokenResponse> {
  return apiFetch<TokenResponse>({ path: "/auth/login", method: "POST", body: payload, noAuthRedirect: true });
}

export async function fetchCurrentUser(opts: { noAuthRedirect?: boolean } = {}): Promise<CurrentUser> {
  return apiFetch<CurrentUser>({ path: "/auth/me", method: "GET", noAuthRedirect: opts.noAuthRedirect });
}

/** Ends every session of this account (server-side revocation). */
export async function logout(): Promise<StatusMessage> {
  return apiFetch<StatusMessage>({ path: "/auth/logout", method: "POST", noAuthRedirect: true });
}

/** 202 with the same message whether or not the address already has an account. */
export async function signup(payload: { email: string; turnstile_token?: string }): Promise<StatusMessage> {
  return apiFetch<StatusMessage>({ path: "/auth/signup", method: "POST", body: payload, noAuthRedirect: true });
}

/** POST /auth/verify {token, password}: verifies the address, sets the chosen password and signs this browser in.
 *  200 {message}; 400 verification_token_invalid / _expired. */
export async function verifyEmail(token: string, password: string): Promise<StatusMessage> {
  return apiFetch<StatusMessage>({ path: "/auth/verify", method: "POST", body: { token, password }, noAuthRedirect: true });
}

export async function resendVerificationEmail(): Promise<StatusMessage> {
  return apiFetch<StatusMessage>({ path: "/auth/verify/resend", method: "POST" });
}

export async function requestPasswordReset(email: string, turnstileToken?: string): Promise<StatusMessage> {
  return apiFetch<StatusMessage>({
    path: "/auth/forgot-password",
    method: "POST",
    body: { email, turnstile_token: turnstileToken },
    noAuthRedirect: true,
  });
}

/** Resets the password and ends every session; the user signs in again afterwards. */
export async function resetPassword(token: string, newPassword: string): Promise<StatusMessage> {
  return apiFetch<StatusMessage>({
    path: "/auth/reset-password",
    method: "POST",
    body: { token, new_password: newPassword },
    noAuthRedirect: true,
  });
}

/**
 * Changes the password. The API answers with a new session (and sets a new cookie) for this
 * browser and revokes every other session of the account.
 */
export async function changePassword(currentPassword: string, newPassword: string): Promise<TokenResponse> {
  return apiFetch<TokenResponse>({
    path: "/auth/change-password",
    method: "POST",
    body: { current_password: currentPassword, new_password: newPassword },
  });
}

export async function getGithubAuthUrl(): Promise<string> {
  const data = await apiFetch<{ url: string }>({ path: "/auth/github", method: "GET", noAuthRedirect: true });
  return data.url;
}

export async function getGoogleAuthUrl(): Promise<string> {
  const data = await apiFetch<{ url: string }>({ path: "/auth/google", method: "GET", noAuthRedirect: true });
  return data.url;
}
