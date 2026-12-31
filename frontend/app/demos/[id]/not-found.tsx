// SPDX-License-Identifier: AGPL-3.0-only
// app/demos/[id]/not-found.tsx
import Link from "next/link";

export default function NotFound() {
  return (
    <div className="min-h-screen bg-slate-950 text-slate-50 flex items-center justify-center px-6">
      <div className="max-w-md rounded-xl border border-slate-700/60 bg-slate-800/40 p-8 text-center">
        <div className="text-2xl font-bold mb-2">Demo not found</div>
        <p className="text-slate-300 mb-6">That demo ID doesn’t exist.</p>
        <Link href="/demos" className="text-emerald-400 hover:text-emerald-300">
          Back to demos index
        </Link>
      </div>
    </div>
  );
}
 