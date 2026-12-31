# Contributing to PViz

Thank you for wanting to help. PViz is maintained by one person, so a little care up front saves everyone time.

## Before you start

- **Security problems** go through the private route in [`SECURITY.md`](SECURITY.md), never a public issue.
- **For anything bigger than a small fix** (a new language, a change to how results are computed, a refactor),
  open an issue first and describe what you want to do. I may already have plans or constraints that change the
  approach, and I would rather say so before you write the code.
- **Be kind.** Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## The license, and the agreement you sign

PViz is licensed under the GNU Affero General Public License, version 3 only (see [`LICENSE`](LICENSE) and
[`NOTICE`](NOTICE)). Before I can merge your first pull request you must agree to the
[Contributor License Agreement](CLA.md). You keep the copyright in your work; the agreement lets the maintainer
distribute it under the project's license now and under others later. To sign, post this comment once on your
pull request:

> I have read the PViz Contributor License Agreement (CLA.md, version 1.0, at commit &lt;first 12 characters of the commit
> hash of CLA.md you read&gt;) and I agree to it for this and all my future Contributions to PViz.

If you contribute on behalf of an employer or other organization, add: "I am authorized to bind
**&lt;organization name&gt;**." The maintainer may ask for written confirmation from someone who can bind it. If your
employer might own what you write, get their written permission first. If more than one person wrote the change, each
author signs.

## Getting set up

The application, the tests and the helper tools run in Docker; you do not need the language toolchains of the
languages PViz analyzes. You do need Docker, Git Bash or a POSIX shell, and a host Python 3 to start the CLI
wrapper `cli/pviz.py` (it only launches the container). Node.js 26 is needed only to run the frontend's own
commands (`npm test`, `npm run lint`) outside Docker.

- **Analyze a repository locally:** `docker build -t pviz-backend:local -f backend/Dockerfile backend`, then
  `python cli/pviz.py analyze PATH` (see [`cli/README.md`](cli/README.md)).
- **Run the whole application locally:** `dev/local-stack.sh` ([`dev/README.md`](dev/README.md)).
- **Run the tests:** the suites run inside the backend image; pass the image you built. The engine and backend
  suites are `tests/run_engine_tests.sh` and `tests/run_backend_tests.sh`; the frontend's unit tests are
  `npm test` in `frontend/`. [`tests/README.md`](tests/README.md) lists every suite and what it needs. On Windows
  with Git Bash, read [`dev/windows/README.md`](dev/windows/README.md) first.
- **Lint and types:** Python is checked by `dev/ci/python_quality.sh` (ruff and mypy at the pinned versions);
  the frontend by `npm run lint` and `npx tsc --noEmit`.

## Making a change

- **One change per commit,** with the reason in the commit message.
- **A test with every behaviour change.** Engine changes need a test in `tests/engine/`; an engine change that is
  meant to change results also updates the accuracy baselines ([`tests/accuracy/README.md`](tests/accuracy/README.md)).
  Backend changes need a test in `tests/backend/`; schema changes need a migration and a test in `tests/s0/`.
- **New source files get the license header.** One line, `SPDX-License-Identifier: AGPL-3.0-only`, which
  `python dev/ci/spdx_headers.py --write` adds for you (CI checks it).
- **Keep it small and focused.** A pull request that does one thing is reviewed faster than one that does five.
- **Do not weaken a safety limit** (clone ceilings, sandbox flags, rate limits, token handling) without an issue
  that discusses it first.
- **No secrets, ever,** in code, tests, fixtures or logs. CI scans every commit. A test that needs a
  credential-shaped string uses an obviously synthetic value (for example `ghp_TestOnlyNotARealToken...`) and
  marks that line with a `gitleaks:allow` comment, so a reviewer can see it is deliberate. Never use a real
  token, even an expired one.
- **AI-assisted contributions are welcome,** on the same terms as any other: you are responsible for everything
  you submit. Read it, run it, and be able to explain it. Make sure generated code does not copy material you
  have no right to submit (see the next point). Large, untested or poorly understood pull requests, however they
  were produced, may be closed without a detailed review.
- **Analysis changes say what they change.** A change to the analyzer or call graph describes in the pull request
  which results move, in which direction, and what it still gets wrong.
- **Test fixtures** must be synthetic or under a license that allows redistribution. Say which, and give the
  upstream commit for anything copied from another project.
- **Third-party code or data** must be under a license compatible with the AGPL, and you must say where it comes
  from in the pull request. Because the maintainer may also license the project under other terms (see the CLA),
  say so if the code is under a license that would not allow that; it may then be declined.
- **Maintainer discretion.** I may decline a contribution that does not fit the project's direction, even if it
  is correct and well made.

## Pull requests

CI (`release-gates`) must pass: it builds the images, runs the suites, scans dependencies and images, and checks
the deployment configuration. I review as time allows, usually within a week. A pull request may be closed if it
goes unanswered for a month or no longer fits the project's direction; that is never a judgement of you.

## Where help is most useful

Accuracy of the call graph for a language, new fixtures and corpus repositories (see `tests/accuracy`), test
coverage, documentation, and reproducible bug reports with a minimal repository that shows the problem.
