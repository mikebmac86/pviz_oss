# Publishing a clean copy

`export_clean.sh` makes a fresh, one-commit copy of this repository for publication (see its header for what it
checks). The history of the private repository is not published.

## Steps

1. Merge what should be published into the branch you export from, and make sure CI is green.
2. Dry run, and read the gates and the size report:
   `dev/oss/export_clean.sh --ref main --out ../pviz-export --dry-run`
3. Fix whatever a gate reports, in the source repository, and repeat until all gates pass.
4. Export for real. The author must be a GitHub noreply address, so that no private address enters public history:
   `dev/oss/export_clean.sh --ref main --out ../pviz-export --repo OWNER/REPO --author "Name <ID+user@users.noreply.github.com>"`
5. Scan the result with the pinned secret scanner (no history is involved, so use `--no-git`):
   `docker run --rm -v "$PWD/../pviz-export:/repo:ro" -w /repo zricethezav/gitleaks:v8.21.2 detect --source . --no-git --redact --no-banner`
6. Create the empty GitHub repository (it stays private until step 8). Before the first push, add the Actions secrets
   the publish job needs. A moved repository publishes with the job's own `GITHUB_TOKEN`; no secret is needed once each
   package's "Manage Actions access" lists the new repository with the Write role (set this before the first push to
   `main`, which starts that job).
7. Push the export. Check that the `release-gates` run is green.
8. Make the repository public, and then, in the same sitting, apply the settings below. On a free GitHub plan a
   private repository cannot have rulesets, branch protection or private vulnerability reporting (the API answers
   "make this repository public"), so these can only be switched on once it is public. Keep the window short: the
   owner is the only writer until they are on.

## Repository settings to apply as soon as it is public

- A ruleset on `main`: require a pull request and the `release-gates` checks; keep CODEOWNERS review for outside
  contributors.
- Private vulnerability reporting, secret scanning with push protection, and Dependabot alerts: on.
- Actions: run workflows from outside collaborators only after approval; the default workflow token read-only.
- Package visibility: container images built by CI are private unless you change them.
- The repository's description, topics, and a link to the hosted service.

The export gates are not a substitute for review: they only catch what they were written to catch.
