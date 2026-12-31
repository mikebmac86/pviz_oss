# Preserving the running images (rollback target) - Phase 6C A2

## Why a registry reference is not enough

| Identifier | What it is | Pullable? |
|---|---|---|
| **Image ID** (`docker inspect -f {{.Image}} <container>`) | Local identity. Classic image store: the digest of the image *config*. containerd image store: the digest of the manifest or index. | **No.** An ID is never guaranteed to exist in any registry. |
| **Repo digest** (`RepoDigests`, `repo@sha256:...`) | The registry manifest the image was pulled from. | Yes, while the registry keeps that manifest and the droplet can read it. |
| **Tag** (`:main`) | A mutable pointer. | Pulls whatever the tag points to *now*. |
| **Revision label** (`org.opencontainers.image.revision`) | The commit the image says it was built from. Absent on today's images. | No. It is metadata only. |

Today's production images run from `:main` tags; GHCR currently denies the droplet, and
the first CI publish after the merge moves `:main`. A repo digest (if `RepoDigests` lists
one) stays pullable only while GHCR keeps the old manifest and access works. **The only
reference that is guaranteed to bring back the exact running bytes is a copy of the image
itself.**

## Procedure (operator, approved; before the first release)

```bash
cd /home/pviz/pviz/deploy            # the live deploy directory
df -h /                              # expect > 15 GB free (Phase 6: 65 GB)
bash ops/preserve_running_images.sh --register-current
```

What it does (it pulls, stops, restarts or recreates nothing, and prints no secret):

1. It inventories, per service: the container image ID, the configured reference, repo
   digests, revision label, creation time, and the daemon's image store. This goes to
   `images/inventory-<ts>.txt` and `releases/`.
2. It refuses to continue if the services of one kind (api plus the four workers) run
   different images.
3. It checks free disk against the images' size plus 5 GB.
4. It tags each distinct image `pviz-preserved/<kind>:<id12>` and runs
   `docker save | gzip` into `images/<kind>-<id12>.tar.gz`, then writes a `.sha256` next
   to each archive.
5. It verifies each archive three ways: `sha256sum -c`, `gzip -t`, and that the archive's
   `manifest.json` names the preserved tag.
6. It writes `releases/prod-preserved-<ts>.env`, a rollback manifest:
   - `pviz-preserved/*` references, each archive and the exact image IDs;
   - no engine settings (the preserved pre-P3 images run their default engine, legacy);
   - `PVIZ_API_HEALTH_PATH=/live`;
   - `PVIZ_SKIP_REVISION_CHECK=1` and `PVIZ_REQUIRE_INTERNAL_API_KEY=0`.
7. With `--register-current`, and only if no `releases/current.env` exists, it points
   `current.env` at that manifest. The first `deploy.sh` run then makes it `previous.env`,
   which is the target of `deploy.sh --rollback`.

**Pass:** `PRESERVE=PASS`; four archives with `.sha256` files; `releases/current.env` points
to `prod-preserved-<ts>.env`. Expected run time is a few minutes; the backend archive is
about 0.7-0.9 GB.

**Then confirm the restore path without changing anything:**
`bash deploy.sh --check releases/prod-preserved-<ts>.env`. Every image should report
`present locally` (or `archive verified`).

Keep a second copy off the droplet as well (operator workstation or a private bucket).
A droplet snapshot also contains the archives.

## How deploy.sh restores from it

`ensure_image` tries the following, in order, for every image a run needs:

1. **present locally** with the expected ID;
2. **pull by digest** (registry references only);
3. **load the archive**, after its checksum verifies, then confirm that the loaded ID
   equals `PVIZ_EXPECT_*_ID`.

A preserved image therefore needs neither GHCR nor the old tags. A tag reference that is
not `pviz-preserved/*` with an archive is refused (exit 2).

## Evidence (local, Phase 6C)

- **containerd store (this machine):** save, then `rmi` (image gone), then `load`,
  restored the identical image ID
  (`validation/phase6c/standin`, `validation/phase6c/rehearsal`).
- **Rehearsal step 7:**
  - The registry was stopped, and the old backend and frontend images were deleted.
  - `deploy.sh --check` found the archives verified.
  - `deploy.sh --rollback` loaded both archives, the IDs matched, and the `/live` and
    database gates passed.
  - The old MCP image came back the same way in the MCP-only rollback.
- **Classic store:** see `validation/phase6c/classic-store/` (Docker-in-Docker with the
  containerd snapshotter off).
