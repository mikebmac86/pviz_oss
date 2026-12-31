// SPDX-License-Identifier: AGPL-3.0-only
// components/layout/SourceLink.tsx - the "Source code" link. The AGPL (section 13) asks a hosted modified version to
// offer its users the source, so it sits in the footer of every public page and in the footer of the signed-in app.
import { OPEN_SOURCE_NOTICE_ENABLED, OPEN_SOURCE_REPO_URL } from "@/lib/openSource";

export function SourceLink({ className }: { className: string }) {
  if (!OPEN_SOURCE_NOTICE_ENABLED) return null;
  return (
    <a href={OPEN_SOURCE_REPO_URL} target="_blank" rel="noopener noreferrer" className={className}>
      Source code
    </a>
  );
}
