// SPDX-License-Identifier: AGPL-3.0-only
// lib/providers.ts — where a repository can come from: the wording and links the submit form needs for each hosting
// service. The rules themselves (hosts, paths, token shapes) live on the server (backend/services/repo_providers.py);
// this file only helps a person fill the form in, and the server checks everything again.

export type ProviderKey = "github" | "gitlab" | "bitbucket";

export interface ProviderInfo {
  key: ProviderKey;
  label: string;
  host: string;
  /** Placeholder of the repository box. */
  repoPlaceholder: string;
  /** Placeholder of the token box. */
  tokenPlaceholder: string;
  /** Where a person creates a token, and what to call that page. */
  tokenUrl: string;
  tokenLinkText: string;
  /** The advice after the link: what the token needs. */
  tokenAdvice: string;
}

export const PROVIDERS: Record<ProviderKey, ProviderInfo> = {
  github: {
    key: "github",
    label: "GitHub",
    host: "github.com",
    repoPlaceholder: "owner/name or https://github.com/owner/name",
    tokenPlaceholder: "github_pat_… or ghp_…",
    tokenUrl: "https://github.com/settings/personal-access-tokens/new",
    tokenLinkText: "fine-grained token",
    tokenAdvice: "limited to this repository, with read-only access to its contents and a short expiry. Revoke it on GitHub whenever you like.",
  },
  gitlab: {
    key: "gitlab",
    label: "GitLab",
    host: "gitlab.com",
    repoPlaceholder: "group/name or https://gitlab.com/group/subgroup/name",
    tokenPlaceholder: "glpat-…",
    tokenUrl: "https://gitlab.com/-/user_settings/personal_access_tokens",
    tokenLinkText: "personal, project or group access token",
    tokenAdvice: "with only the read_repository scope and a short expiry. Revoke it on GitLab whenever you like.",
  },
  bitbucket: {
    key: "bitbucket",
    label: "Bitbucket",
    host: "bitbucket.org",
    repoPlaceholder: "workspace/name or https://bitbucket.org/workspace/name",
    tokenPlaceholder: "ATATT… or ATCTT…",
    tokenUrl: "https://id.atlassian.com/manage-profile/security/api-tokens",
    tokenLinkText: "Bitbucket API token",
    tokenAdvice:
      "with read access to repositories and a short expiry (a repository access token also works). Bitbucket app passwords no longer work. Revoke the token whenever you like.",
  },
};

export const PROVIDER_ORDER: ProviderKey[] = ["github", "gitlab", "bitbucket"];

const HOSTS: Record<string, ProviderKey> = {
  "github.com": "github",
  "www.github.com": "github",
  "gitlab.com": "gitlab",
  "bitbucket.org": "bitbucket",
};

/** The provider a pasted address is on, or null when it is not a full address on a supported host. */
export function providerOfAddress(address: string): ProviderKey | null {
  const m = /^\s*https?:\/\/([^/\s?#:@]+)/i.exec(address);
  if (!m) return null;
  return HOSTS[m[1].toLowerCase()] ?? null;
}

/** "owner/name" (or "group/sub/name") for display, whichever host the address is on. */
export function displayPath(repoUrl: string): string {
  return repoUrl.replace(/^https?:\/\/(www\.)?(github\.com|gitlab\.com|bitbucket\.org)\//i, "").replace(/\.git$/i, "");
}

export function providerLabel(key: string | null | undefined): string {
  return key && key in PROVIDERS ? PROVIDERS[key as ProviderKey].label : PROVIDERS.github.label;
}
