// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/feedback.ts — the public feedback form (POST /api/contact).
//
// Server side the endpoint verifies a Turnstile token, limits messages per client and per day,
// checks the input and sends the message by e-mail; nothing is stored (backend api/contact.py).
import { apiFetch } from "@/lib/api/client";

export interface FeedbackMessage {
  name: string;
  email: string;
  subject: string;
  message: string;
  /** Hidden field people never fill in; a bot that fills it is ignored by the server. */
  website: string;
  turnstile_token?: string;
}

export async function sendFeedback(body: FeedbackMessage): Promise<{ success: boolean; message: string }> {
  return apiFetch({ path: "/api/contact", method: "POST", body, noAuthRedirect: true });
}
