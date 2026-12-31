# Security policy

PViz analyzes repositories that strangers submit, so its security matters to the people who use it. If you find
a vulnerability, please tell me privately first so it can be fixed before it is public.

## How to report

Use GitHub's private vulnerability reporting: open
<https://github.com/mikebmac86/pviz_oss/security/advisories/new> and describe the problem. Please do not open a public
issue or pull request for a vulnerability.

If you cannot use GitHub, write to mikemc@pvizgenerator.com with "PViz security" in the subject. Send only a short
description and ask for a safe way to send the details; do not put exploit details or secrets in that first message.

A useful report has: what the problem is, where it is (file and line, or the URL and request), the steps or input
that trigger it, what an attacker gains, and, if you have one, a suggested fix. A minimal proof of concept helps.

Please redact your evidence. Do not include real access tokens, passwords, session cookies or other secrets (use
placeholders, or revoke the real ones first), and do not include other people's personal data or private repository
contents beyond the minimum that shows the problem.

I maintain PViz alone, so these are goals, not guarantees: I aim to acknowledge a report within 7 days, to tell you
whether I consider it valid within 14 days, and to fix confirmed problems in proportion to their severity. I will
keep you informed, and I am glad to credit you in the advisory if you want that.

## What is in scope

- The code in this repository.
- The hosted service at pvizgenerator.com and its API at api.pvizgenerator.com, within the testing rules below.

Of most interest: anything that lets one user read or change another user's data, bypass sign-in, escalate
privileges, make the server fetch internal or arbitrary hosts, escape the analysis sandbox, read other users'
repositories or access tokens, or leak secrets.

## Out of scope

- Volumetric denial of service, and findings that need a large amount of traffic.
- Social engineering, physical access, and attacks on third parties (GitHub, GitLab, Bitbucket, Cloudflare and
  other services PViz uses).
- Automated scanner output with no demonstrated impact, missing best-practice headers with no exploit, and
  issues only in an old or modified self-hosted deployment.
- Vulnerabilities in a dependency with no demonstrated effect on PViz (report those upstream).

## Testing the hosted service

Only systems I control are covered: the hosted service and API listed above, and your own copy of this code running
on your own machines. Anything else is not, including GitHub, GitLab, Bitbucket, Cloudflare, the mail provider and any
other third party the service uses, and I cannot give permission to test them.

Please keep to your own account and your own data. Do not access, change or delete other users' data, do not run
high-rate or automated scans, do not attempt denial of service, and do not submit repositories you have no right to
analyze. If you reach another user's data by accident, stop and report it without keeping a copy. Analyses run
under per-account limits; do not try to exhaust them.

If you follow these rules and act in good faith, I will not take legal action against your research of those systems
and will treat it as authorized. This is my own statement about systems I control. It does not bind anyone else, such
as a hosting provider or another user, and it does not protect you if you act outside these rules.

## Disclosure

I prefer coordinated disclosure: a fix first, then a public advisory. If a report is valid and a fix is not
released within 90 days of the report, you may publish your findings after telling me.

## What the design assumes, for researchers

- The analysis never executes the submitted repository's code. It parses files statically.
- Each analysis runs in its own container with no network at all, a read-only root filesystem, all Linux
  capabilities dropped, `no-new-privileges`, memory and CPU limits, a deadline after which it is killed, and no
  application secrets in its environment. The container runs under gVisor (`runsc`), a user-space kernel, so the
  analysis does not make system calls to the host kernel directly (`PVIZ_SANDBOX_RUNTIME`; unset it and Docker's
  default `runc` is used, which shares the host kernel). gVisor does not enforce the container's process-count
  limit, so a runaway process is bounded by the memory and CPU limits and the deadline instead.
- Cloning is bounded while it downloads (bytes and entries), only from an exact allowlist of hosts, without
  following redirects. Access tokens for private repositories are encrypted, used for one clone, and deleted
  afterwards.
- Production secrets live only in the host's environment file and are never in this repository.

Findings that show any of these assumptions failing are exactly what I want to hear about.

## Supported versions

The hosted service and the latest commit on `main`. There are no maintained release branches. If I begin publishing
tagged releases, this section will say which of them receive security fixes.
