// SPDX-License-Identifier: AGPL-3.0-only
// lib/openSource.ts - where the source code is, and whether the site says so.
//
// The "now open source" notice (components/layout/OpenSourceNotice.tsx) and the footer's source link read this.
// Set OPEN_SOURCE_NOTICE_ENABLED to false to hide both. The AGPL (section 13) asks a service that runs a modified
// version to offer its users the source, so the footer link should stay for as long as the service runs this code.

export const OPEN_SOURCE_REPO_URL = "https://github.com/mikebmac86/pviz_oss";

export const OPEN_SOURCE_NOTICE_ENABLED = true;

/** Bumped when the wording changes enough that a reader who dismissed the old notice should see the new one. */
export const OPEN_SOURCE_NOTICE_KEY = "pviz:open-source-notice:v1";
