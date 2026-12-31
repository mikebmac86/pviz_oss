# End-to-end browser flows

A real browser drives the real frontend against the real API, database, Valkey and object store. Nothing is
mocked (the visual harness in `e2e/visual` is the mocked counterpart).

| Flow | What it proves |
|---|---|
| `sign_up_verify_and_sign_in` | Sign-up, the verification email (file mode), its link, sign-in, landing on the dashboard |
| `wrong_password_is_refused_and_stays_on_the_form` | A refused sign-in is explained and nothing navigates |
| `a_protected_page_sends_an_anonymous_visitor_to_sign_in_and_back` | The sign-in redirect and the `next` return path |
| `an_analysis_request_is_validated_then_queued` | The new-analysis form refuses a non-GitHub address, creates a job for a valid one, the job page and the job list show it |
| `sign_out_ends_the_session` | Sign-out from the account menu; a protected page then asks for sign-in |
| `the_demos_render_without_an_account` | The public demo pages render for an anonymous visitor |

## Running

```bash
# once per frontend change: an image built for the local addresses the stack uses
docker build -t pviz-e2e/frontend --build-arg NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 frontend

# any backend image (the one CI builds, or a local one)
bash e2e/flows/run.sh <backend image> pviz-e2e/frontend <out dir> [flow names...]
```

`run.sh` starts a throwaway stack (`compose.e2e.yml`, project `pviz-e2e`, internal network only), runs
`flows.py` in the Playwright tool image inside the edge proxy's network namespace, and always removes the stack
and its volumes. Screenshots of failed flows, `flows.log` and `stack.log` go to the out dir. About two minutes
on a warm machine (the flows themselves take about ten seconds).

No analysis worker runs: an analysis stays queued. Running one needs the analyzer sandbox launcher and network
access to GitHub, which a browser test should not depend on.

Not in CI yet: it would be its own job (frontend image build plus the stack), several minutes per push.
