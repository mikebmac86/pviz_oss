// SPDX-License-Identifier: AGPL-3.0-only
// proxy.ts
import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";
import { jwtVerify } from "jose";

const PUBLIC_PATHS = [
  "/",
  "/about",
  "/login",
  "/signup",
  "/faq",
  "/privacy",
  "/contact",
  "/terms",
  "/blog",
  "/signup/verify-pending",
  "/verify",
  "/forgot-password",
  "/reset-password",
  "/demos",
  "/auth/github/callback",
  "/auth/google/callback",
];

function isPublic(pathname: string) {
  return PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(p + "/"));
}

// Paths we consider "protected app surface".
// (The retired /tokens, /billing and /pricing URLs are redirected in next.config.ts, which runs
// before this proxy, so they never reach it.)
const PROTECTED_PREFIXES = ["/dashboard", "/jobs", "/slices", "/usage", "/account"];

function isProtected(pathname: string) {
  return PROTECTED_PREFIXES.some((p) => pathname === p || pathname.startsWith(p + "/"));
}

/**
 * IMPORTANT:
 * - This runs in Next.js middleware (Edge/runtime).
 * - JWT verification here is best-effort only.
 * - Never fail-closed due to JWT verification issues; backend remains the source of truth.
 */

const API_INTERNAL_URL =
  process.env.PVIZ_API_INTERNAL_URL?.replace(/\/+$/, "") ||
  process.env.PVIZ_API_URL_INTERNAL?.replace(/\/+$/, "") ||
  "http://localhost:8000";

const JWT_SECRET =
  process.env.JWT_SECRET_KEY ||
  process.env.JWT_SECRET_KEY_KEY ||
  process.env.jwt_secret_key ||
  "";

const FALLBACK_TO_BACKEND_ME =
  (process.env.PVIZ_AUTH_MW_FALLBACK_ME ?? "false").toLowerCase() === "true";

const ENFORCE_VERIFIED =
  (process.env.PVIZ_AUTH_MW_ENFORCE_VERIFIED ?? "true").toLowerCase() === "true";

type VerifiedClaim = boolean | null;

async function readVerifiedFromJwt(token: string): Promise<VerifiedClaim> {
  if (!JWT_SECRET) return null;

  try {
    const { payload } = await jwtVerify(token, new TextEncoder().encode(JWT_SECRET), {
      algorithms: ["HS256"],
    });

    const v = payload?.is_verified;
    return typeof v === "boolean" ? v : null;
  } catch {
    return null;
  }
}

export async function proxy(req: NextRequest) {
  const { pathname } = req.nextUrl;
  const token = req.cookies.get("pviz_auth")?.value ?? null;

  // ---------------------------------------------------
  // Never redirect RSC fetches or you'll create loops
  // ---------------------------------------------------
  const isRscHeader = req.headers.get("rsc") === "1";
  const isRscQuery = req.nextUrl.searchParams.has("_rsc");
  if (isRscHeader || isRscQuery) return NextResponse.next();

  // Allow Next internals and API routes to pass untouched
  if (
    pathname.startsWith("/_next") ||
    pathname.startsWith("/api") ||
    pathname === "/favicon.ico"
  ) {
    return NextResponse.next();
  }

  // ✅ Root path: Always show landing page (logged in or not)
  if (pathname === "/") {
    return NextResponse.next();
  }

  // Public routes pass
  if (isPublic(pathname)) return NextResponse.next();

  // Not a protected page? Let it through.
  if (!isProtected(pathname)) return NextResponse.next();

  // Protected sections require auth
  if (!token) {
    const response = redirectToLogin(req, pathname);
    // ✅ Prevent browser caching of redirect (fixes back button issue)
    response.headers.set('Cache-Control', 'no-store, no-cache, must-revalidate, proxy-revalidate');
    response.headers.set('Pragma', 'no-cache');
    response.headers.set('Expires', '0');
    return response;
  }

  // ===================================================
  // Verification gating (best-effort)
  // ===================================================
  if (!ENFORCE_VERIFIED) {
    const response = NextResponse.next();
    // ✅ Prevent caching of protected pages
    response.headers.set('Cache-Control', 'no-store, must-revalidate');
    return response;
  }

  const verified = await readVerifiedFromJwt(token);

  if (verified === false) {
    const response = redirectToVerifyPending(req, pathname);
    // ✅ Prevent caching of verify redirect
    response.headers.set('Cache-Control', 'no-store, must-revalidate');
    return response;
  }

  if (verified === null && FALLBACK_TO_BACKEND_ME) {
    try {
      const meRes = await fetch(`${API_INTERNAL_URL}/auth/me`, {
        headers: {
          cookie: req.headers.get("cookie") ?? "",
        },
        cache: "no-store",
      });

      if (meRes.ok) {
        const me = await meRes.json();
        if (me && me.is_verified === false) {
          const response = redirectToVerifyPending(req, pathname);
          // ✅ Prevent caching of verify redirect
          response.headers.set('Cache-Control', 'no-store, must-revalidate');
          return response;
        }
      }
    } catch {
      // do not fail closed
    }
  }

  // ✅ Prevent caching of protected pages
  const response = NextResponse.next();
  response.headers.set('Cache-Control', 'no-store, must-revalidate');
  return response;
}

// ----- Helpers -----

function redirectToLogin(req: NextRequest, pathname: string) {
  const url = req.nextUrl.clone();
  url.pathname = "/login";
  url.searchParams.set("next", pathname || "/");
  return NextResponse.redirect(url);
}

function redirectToVerifyPending(req: NextRequest, pathname: string) {
  const url = req.nextUrl.clone();
  url.pathname = "/signup/verify-pending";
  url.searchParams.set("next", pathname || "/dashboard");
  return NextResponse.redirect(url);
}