// SPDX-License-Identifier: AGPL-3.0-only
// components/home/slideShared.ts — what every slide drawing shares: the 400 x 280 canvas and two text helpers.
export const W = 400;
export const H = 280;

/** 12,345 -> "12,345"; used for every count on a slide. */
export const n = (v: number) => v.toLocaleString("en-US");

/** A path cut to its last `keep` characters with a leading ellipsis, so the file name always shows. */
export function tail(s: string, keep: number): string {
  return s.length <= keep ? s : `…${s.slice(s.length - keep + 1)}`;
}
