// SPDX-License-Identifier: AGPL-3.0-only
// components/legal/TermsContent.tsx — Terms of Service for the free service.
//
// PROVISIONAL (PVIZ-RELAUNCH-008, revised in 009: verification checks, no automated sign-ups,
// support expectations): written to match the implemented free service. Not legal advice and not
// approved; every section needs owner / legal review before publication (validation/P6b/REPORT.md, L-1). The paid-service terms it replaces are in git history.
import Link from "next/link";
import { SUPPORT_EMAIL } from "@/lib/faqContent";
import { LegalDoc } from "./LegalDoc";

export function TermsContent() {
  return (
    <LegalDoc
      title="Terms of Service"
      intro={<p>These terms apply to your use of PViz, a free code-analysis service for repositories on GitHub, GitLab.com and Bitbucket Cloud.</p>}
    >
      <section>
        <h2>1. The service</h2>
        <p>
          PViz analyzes repositories on GitHub, GitLab.com or Bitbucket Cloud that you submit and provides structured analysis results, a guide
          to reading them, and focused “slices” of those results for you to download. The service is free to use with
          an account.
        </p>
        <p>
          The PViz software is published separately under the GNU AGPL-3.0 (see the source repository). These terms
          cover your use of this hosted service, not your rights to the software.
        </p>
      </section>
      <section>
        <h2>2. Your account</h2>
        <ul>
          <li>You need an account with a verified email address to run analyses. You can also sign in with GitHub or Google.</li>
          <li>Keep your sign-in details secure. You are responsible for activity under your account.</li>
          <li>One person per account; do not create accounts to get around usage limits, and do not create accounts automatically.</li>
          <li>Sign-up, password reset, the feedback form and repeated sign-in attempts may require a verification check (Cloudflare Turnstile).</li>
        </ul>
      </section>
      <section>
        <h2>3. Fair use and limits</h2>
        <ul>
          <li>
            Each account has limits on the number of analyses and slices and on repository size. Your current limits
            are shown on your usage page. We may change limits to keep the service available for everyone.
          </li>
          <li>The service as a whole may be at capacity or paused at times; submissions are then refused until capacity is available. There is no guarantee of availability or of how long an analysis takes.</li>
          <li>Do not attempt to circumvent limits, overload the service, or interfere with other users.</li>
        </ul>
      </section>
      <section>
        <h2>4. What you may analyze</h2>
        <ul>
          <li>Public repositories on GitHub, GitLab.com or Bitbucket Cloud, and private repositories you are authorized to access, using an access token you provide from that host. Use a token with read-only access limited to that repository, and revoke it when you no longer need it.</li>
          <li>Submit only repositories you are permitted to analyze (for a private repository, one you have the right to share with this service), and use the results in line with the repository’s license.</li>
        </ul>
      </section>
      <section>
        <h2>5. Results</h2>
        <ul>
          <li>We claim no ownership of the code you analyze or of your results.</li>
          <li>Results are kept for a limited period and then deleted automatically. Download what you need to keep.</li>
          <li>Results are produced by automated static analysis and may be incomplete or inaccurate.</li>
        </ul>
      </section>
      <section>
        <h2>6. Suspension and termination</h2>
        <p>
          We may suspend or close accounts that violate these terms or abuse the service. You can stop using the
          service at any time and ask us to delete your account by contacting support.
        </p>
      </section>
      <section>
        <h2>7. Changes to the service</h2>
        <p>
          PViz previously offered paid tokens, plans, hosted AI reports and an MCP integration; these were retired. We
          may change, limit or discontinue features in the future.
        </p>
      </section>
      <section>
        <h2>8. Disclaimer and liability</h2>
        <p>
          The service is provided “as is”, without warranties of any kind. To the extent permitted by law, PViz is not
          liable for indirect or consequential damages arising from use of the service or its results.
        </p>
      </section>
      <section>
        <h2>9. Contact</h2>
        <p>
          PViz is a free project: feedback is welcome, but there is no guaranteed support, response time or fix.
          Questions about these terms: <a className="text-emerald-300 underline underline-offset-4" href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a>. See also our{" "}
          <Link className="text-emerald-300 underline underline-offset-4" href="/privacy">privacy policy</Link>.
        </p>
      </section>
    </LegalDoc>
  );
}
