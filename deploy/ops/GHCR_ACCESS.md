# GHCR read access for the droplet (D4)

## What happened

During the post-Phase 6A recovery, `deploy.sh` stopped at `docker compose pull`:
`ghcr.io/mikebmac86/pviz-worker:main: denied`. The running containers kept their local
images, so production was restored without a pull.

## How images get to GHCR (from the repository)

- The old `.github/workflows/docker-ghcr.yml` (replaced in this release by
  `release-gates.yml`) logged in with the repository secrets `GHCR_USERNAME` /
  `GHCR_TOKEN` (a personal access token) and pushed `pviz-api:main`, `pviz-worker:main`
  (namespace `GHCR_USERNAME`) and `pviz-frontend:main` / `:latest` (namespace = repository
  owner). `pviz-mcp-server` is published by its own repository's workflow with
  `GITHUB_TOKEN`.
- `release-gates.yml` publishes with the job's own `GITHUB_TOKEN` (`packages: write`), logging in as
  the workflow actor; there is no personal access token and no `GHCR_*` secret. One-time setup: in each
  package's settings (`pviz-api`, `pviz-worker`, `pviz-frontend`), "Manage Actions access" must list this
  repository with the Write role.
- The droplet pulls with whatever `docker login ghcr.io` the deploy user (`pviz`) or root
  stored in `~/.docker/config.json` (or a credential helper).

## Likely causes of `denied` (in order)

1. The droplet's stored GHCR credential is a personal access token that has **expired**
   or been **revoked** (classic PATs often have an expiry date).
2. The token lacks the **`read:packages`** scope (or its owner lost access to the package).
3. The credential is missing for the user that runs `deploy.sh` (login was done as
   another user, e.g. root vs `pviz`), so the pull is anonymous and the package is private.
4. The package's visibility or access settings changed (Profile → Packages →
   `pviz-worker` → Package settings).

`denied` (rather than `unauthorized`) is what GHCR returns for both an anonymous pull of
a private package and a token without access, so 1-3 are indistinguishable from the
error alone; the checks below tell them apart without exposing any value.

## Operator checks (read-only; print no secrets)

Run as the user that runs `deploy.sh`:

```bash
# 1. Is there a stored credential for ghcr.io, and where? (names only)
jq -r '(.auths // {}) | keys[]' ~/.docker/config.json 2>/dev/null   # expect: ghcr.io
jq -r '.credsStore // "none", (.credHelpers // {} | keys[])' ~/.docker/config.json 2>/dev/null
# 2. Can that credential read each image? (OK / DENIED only)
bash /home/pviz/pviz/deploy/ops/ghcr_access_check.sh ghcr.io/mikebmac86/pviz-worker:main \
     ghcr.io/mikebmac86/pviz-api:main ghcr.io/mikebmac86/pviz-frontend:main \
     ghcr.io/mikebmac86/pviz-mcp-server:main
```

In GitHub (web UI): Settings → Developer settings → Personal access tokens: find the
droplet's token by its note, check **expiry** and that it has **`read:packages`**.
Profile → Packages → each package → Package settings: visibility and who has access.

## Restoring read access (operator; nothing here requests or displays a token)

1. Create a **dedicated, read-only** token for the droplet: classic PAT with only
   `read:packages`, an expiry you track (calendar reminder), note "pviz droplet pull".
   Do not use a token that can write packages.
2. On the droplet, as the deploy user, log in without the token touching the shell
   history or the process list:
   `docker login ghcr.io -u <github-user> --password-stdin < /path/to/token-file`
   then delete the token file (`shred -u`). The credential lands in
   `~/.docker/config.json` (mode 0600).
3. Re-run step 2 of the checks: every image must report OK.
4. Revoke the old token in GitHub once the new one works.

## Which images need registry access (Phase 6C)

| Image | Source | Needed for | Access check (manifest only, no layers pulled) |
|---|---|---|---|
| backend `ghcr.io/mikebmac86/pviz-api@sha256:<CI digest>` (same digest as `pviz-worker`) | CI `release-gates.yml` after the merge | the application release | `ghcr_access_check.sh <ref>` → OK |
| frontend `ghcr.io/mikebmac86/pviz-frontend@sha256:<CI digest>` | CI | the application release | same |
| MCP `ghcr.io/mikebmac86/pviz-mcp-server@sha256:<CI digest>` | MCP repository CI after its merge | the MCP window only | same |
| caddy | Docker Hub | an edge window only (`--with-edge`) | `docker buildx imagetools inspect caddy@sha256:<digest>` |
| **today's running images** | preserved archives (`IMAGE_PRESERVATION.md`) | rollback | **none**: `deploy.sh --check releases/prod-preserved-<ts>.env` → present locally / archive verified |

Before CI has published, the credential can still be tested against the existing
packages: `ghcr_access_check.sh ghcr.io/mikebmac86/pviz-worker:main ghcr.io/mikebmac86/pviz-api:main ghcr.io/mikebmac86/pviz-frontend:main ghcr.io/mikebmac86/pviz-mcp-server:main`.
That reads manifests; it pulls and changes nothing.

Notes:

- GitHub Packages authenticates container pulls with a **classic** personal access
  token. Give it `read:packages` only, and an expiry you track.
- The token's owner needs read access to each package. Packages linked to the private
  repository inherit its access.
- `docker login` stores the credential base64-encoded in `~/.docker/config.json` unless
  a credential helper is configured. Keep that file 0600 and the deploy user's home
  private.

## Release prerequisite

`deploy.sh --check <manifest>` must report every image needed by the run as `present
locally`, `registry access OK` (manifest readable, nothing pulled) or `archive verified`.
A pull by the immutable digest happens inside the authorized deployment (step 2), before
any recreation. A run whose images cannot be acquired stops before changing anything.
