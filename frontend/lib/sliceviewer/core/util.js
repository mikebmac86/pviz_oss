// SPDX-License-Identifier: AGPL-3.0-only
// core/util.js - small pure helpers. No DOM, no globals.

export class SliceError extends Error {
  constructor(message) {
    super(message);
    this.name = "SliceError";
  }
}

export const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

/** A string clamped to `max` characters; anything that is not a string becomes `fallback`. */
export function clampStr(v, max, fallback = "") {
  if (typeof v !== "string") return fallback;
  return v.length > max ? v.slice(0, max) : v;
}

export function int(v, fallback = 0) {
  return Number.isFinite(v) ? Math.trunc(v) : fallback;
}

export function basename(p) {
  const i = Math.max(p.lastIndexOf("/"), p.lastIndexOf("\\"));
  return i >= 0 ? p.slice(i + 1) : p;
}

export function dirname(p) {
  const i = Math.max(p.lastIndexOf("/"), p.lastIndexOf("\\"));
  return i >= 0 ? p.slice(0, i) : "";
}

/** FNV-1a, 32 bit: a stable hash for colours and ordering. */
export function hash32(str) {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}
