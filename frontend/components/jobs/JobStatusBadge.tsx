// SPDX-License-Identifier: AGPL-3.0-only
// components/jobs/JobStatusBadge.tsx
import { CheckCircle2, CircleDashed, CircleSlash, Clock, Loader2, XCircle } from "lucide-react";
import { STATUS_LABEL, type JobStatus } from "@/lib/api/jobs";

const STYLE: Record<JobStatus, string> = {
  queued: "border-slate-500/50 bg-slate-800 text-slate-200",
  running: "border-sky-500/50 bg-sky-950/60 text-sky-200",
  completed: "border-emerald-500/50 bg-emerald-950/60 text-emerald-200",
  failed: "border-red-500/50 bg-red-950/60 text-red-200",
  cancel_requested: "border-amber-500/50 bg-amber-950/60 text-amber-200",
  canceled: "border-slate-500/50 bg-slate-800 text-slate-300",
};

const ICON = {
  queued: Clock,
  running: Loader2,
  completed: CheckCircle2,
  failed: XCircle,
  cancel_requested: CircleDashed,
  canceled: CircleSlash,
} as const;

export function JobStatusBadge({ status }: { status: JobStatus }) {
  const Icon = ICON[status] ?? Clock;
  return (
    <span
      data-status={status}
      className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full border px-2.5 py-1 text-xs font-medium ${STYLE[status] ?? STYLE.queued}`}
    >
      <Icon aria-hidden className={`h-3.5 w-3.5 ${status === "running" ? "animate-spin motion-reduce:animate-none" : ""}`} />
      {STATUS_LABEL[status] ?? status}
    </span>
  );
}
