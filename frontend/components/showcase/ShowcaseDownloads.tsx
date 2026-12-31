// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseDownloads.tsx

import type { ShowcaseItem, ShowcaseMetrics } from "@/lib/showcase/types";

type Props = {
  item: ShowcaseItem;
  metrics: ShowcaseMetrics | null;
};

export function ShowcaseDownloads({ item, metrics }: Props) {
  const assets = item.assets ?? {};

  const snapshotFiles = assets.snapshotFiles ?? [];
  const evidenceFiles = assets.evidenceFiles ?? [];

  const hasPrimary = Boolean(assets.reportPdf);
  const hasSnapshots = snapshotFiles.length > 0;
  const hasEvidenceFiles = evidenceFiles.length > 0;

  const hasArtifacts =
    hasPrimary ||
    hasSnapshots ||
    hasEvidenceFiles ||
    Boolean(assets.metricsJson);

  return (
    <section className="rounded-xl border border-slate-700/60 bg-slate-800/60 p-6 shadow-sm">
      {hasArtifacts ? (
        <>
          {/* Primary CTA row — PDF report */}
          {hasPrimary ? (
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div>
                <p className="text-sm font-semibold text-slate-100">
                  Analysis report
                </p>
                <p className="mt-0.5 text-xs text-slate-400">
                  The report is the narrative. The supporting files are the
                  evidence.
                </p>
              </div>

              <a
                href={assets.reportPdf!}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex flex-shrink-0 items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-slate-950 transition-colors hover:bg-emerald-500"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  viewBox="0 0 16 16"
                  fill="currentColor"
                  className="h-3.5 w-3.5"
                >
                  <path d="M8.75 2.75a.75.75 0 0 0-1.5 0v5.69L5.03 6.22a.75.75 0 0 0-1.06 1.06l3.5 3.5a.75.75 0 0 0 1.06 0l3.5-3.5a.75.75 0 0 0-1.06-1.06L8.75 8.44V2.75Z" />
                  <path d="M3.5 9.75a.75.75 0 0 0-1.5 0v1.5A2.75 2.75 0 0 0 4.75 14h6.5A2.75 2.75 0 0 0 14 11.25v-1.5a.75.75 0 0 0-1.5 0v1.5c0 .69-.56 1.25-1.25 1.25h-6.5c-.69 0-1.25-.56-1.25-1.25v-1.5Z" />
                </svg>
                Open report (PDF)
              </a>
            </div>
          ) : null}

          {/* Evaluation / supporting evidence */}
          {hasEvidenceFiles ? (
            <div
              className={
                hasPrimary
                  ? "mt-6 border-t border-slate-700/60 pt-5"
                  : ""
              }
            >
              <h3 className="text-sm font-semibold text-slate-300">
                Evaluation evidence
              </h3>
              <p className="mt-0.5 text-xs text-slate-400">
                Primary artifacts for auditing the evaluation and its source
                records.
              </p>

              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                {evidenceFiles.map((asset) => {
                  const filename =
                    asset.file.split("/").pop() ?? "evidence.json";

                  return (
                    <a
                      key={asset.file}
                      href={asset.file}
                      download={filename}
                      className="group rounded-xl border border-slate-700/50 bg-slate-900/50 px-3 py-2.5 transition-colors hover:border-slate-600 hover:bg-slate-800/80"
                    >
                      <div className="text-sm font-medium text-slate-200 transition-colors group-hover:text-slate-50">
                        {asset.label}
                      </div>

                      {asset.description ? (
                        <div className="mt-0.5 text-xs text-slate-400">
                          {asset.description}
                        </div>
                      ) : null}
                    </a>
                  );
                })}
              </div>
            </div>
          ) : null}

          {/* Evidence snapshots */}
          {hasSnapshots ? (
            <div
              className={
                hasPrimary || hasEvidenceFiles
                  ? "mt-6 border-t border-slate-700/60 pt-5"
                  : ""
              }
            >
              <h3 className="text-sm font-semibold text-slate-300">
                Evidence snapshots
              </h3>
              <p className="mt-0.5 text-xs text-slate-400">
                Individual PViz bundles per version — download any snapshot for
                your own analysis.
              </p>

              <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {snapshotFiles.map((snapshot) => {
                  const ext =
                    snapshot.file.split(".").pop()?.toLowerCase() ?? "json";

                  const label =
                    ext === "txt"
                      ? "Test log (.txt)"
                      : ext === "pdf"
                        ? "Report (.pdf)"
                        : "PViz snapshot (.json)";

                  const filename =
                    snapshot.file.split("/").pop() ??
                    `${snapshot.version}.${ext}`;

                  return (
                    <a
                      key={snapshot.file}
                      href={snapshot.file}
                      download={filename}
                      className="group rounded-xl border border-slate-700/50 bg-slate-900/50 px-3 py-2.5 transition-colors hover:border-slate-600 hover:bg-slate-800/80"
                    >
                      <div className="text-sm font-medium text-slate-200 transition-colors group-hover:text-slate-50">
                        {snapshot.version}
                      </div>
                      <div className="mt-0.5 text-xs text-slate-400">
                        {label}
                      </div>
                    </a>
                  );
                })}
              </div>
            </div>
          ) : null}

          {/* metrics.json — secondary */}
          {assets.metricsJson ? (
            <div
              className={
                hasPrimary || hasEvidenceFiles || hasSnapshots
                  ? "mt-2"
                  : ""
              }
            >
              <a
                href={assets.metricsJson}
                download="ui-metrics.json"
                className="group flex items-center justify-between rounded-xl border border-slate-700/50 bg-slate-900/50 px-3 py-2.5 transition-colors hover:border-slate-600 hover:bg-slate-800/80"
              >
                <div>
                  <div className="text-sm font-medium text-slate-200 transition-colors group-hover:text-slate-50">
                    UI metrics (.json)
                  </div>
                  <div className="mt-0.5 text-xs text-slate-400">
                    Small UI-ready summary payload
                  </div>
                </div>
              </a>
            </div>
          ) : null}
        </>
      ) : (
        <div>
          <p className="text-sm font-semibold text-slate-100">
            Supporting artifacts
          </p>
          <p className="mt-0.5 text-xs text-slate-400">
            Public downloads have not been published for this showcase.
          </p>
        </div>
      )}

      {/* Provenance footer */}
      {(metrics?.meta?.pvizSchema ||
        metrics?.meta?.schemaVersion ||
        metrics?.meta?.generatedAt ||
        item.publishedAt) ? (
        <div className="mt-5 flex flex-wrap gap-x-5 gap-y-1 border-t border-slate-700/60 pt-4 text-xs text-slate-400">
          {metrics?.meta?.pvizSchema ? (
            <span>
              <span className="text-slate-400">PViz schema</span>{" "}
              <span className="text-slate-300">
                {metrics.meta.pvizSchema}
              </span>
            </span>
          ) : null}

          {metrics?.meta?.schemaVersion ? (
            <span>
              <span className="text-slate-400">Metrics schema</span>{" "}
              <span className="text-slate-300">
                {metrics.meta.schemaVersion}
              </span>
            </span>
          ) : null}

          {metrics?.meta?.generatedAt ? (
            <span>
              <span className="text-slate-400">Generated</span>{" "}
              <span className="text-slate-300">
                {metrics.meta.generatedAt}
              </span>
            </span>
          ) : null}

          {item.publishedAt ? (
            <span>
              <span className="text-slate-400">Published</span>{" "}
              <span className="text-slate-300">{item.publishedAt}</span>
            </span>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}