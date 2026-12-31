// SPDX-License-Identifier: AGPL-3.0-only
// lib/showcase/format.ts

// Hardcoded month names for locale-stable output across Node environments
// (toLocaleString can vary between CI runners and production servers).
const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];

/**
 * Converts "YYYY-MM" to "Month YYYY".
 * Returns the raw string if parsing fails.
 */
export function formatMonthLabel(month: string): string {
  const [yStr, mStr] = month.split("-");
  const y = Number(yStr);
  const m = Number(mStr);
  if (!y || !m || m < 1 || m > 12) return month;
  return `${MONTH_NAMES[m - 1]} ${y}`;
}

/**
 * Formats an ISO date string (e.g. "2026-02-23") as "Month D, YYYY".
 * Returns the raw string if parsing fails.
 */
export function formatPublishedAt(isoDate: string): string {
  const [yStr, mStr, dStr] = isoDate.split("-");
  const y = Number(yStr);
  const m = Number(mStr);
  const d = Number(dStr);
  if (!y || !m || !d || m < 1 || m > 12) return isoDate;
  return `${MONTH_NAMES[m - 1]} ${d}, ${y}`;
}
