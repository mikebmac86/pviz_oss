// SPDX-License-Identifier: AGPL-3.0-only
// components/legal/PrivacyContent.tsx — Privacy policy for the free service.
//
// PROVISIONAL (PVIZ-RELAUNCH-008, revised in 009 for the anti-abuse checks and the feedback form):
// describes the data handling actually implemented by the backend. Not legal advice and not
// approved; owner / legal review required before publication (validation/P6b/REPORT.md, L-2),
// including the naming of hosting, storage and email providers, which this draft describes only
// by role. Cloudflare is named because its Turnstile check is visible on the forms.
import { SUPPORT_EMAIL } from "@/lib/faqContent";
import { LegalDoc } from "./LegalDoc";

export function PrivacyContent() {
  return (
    <LegalDoc title="Privacy Policy" intro={<p>This policy explains what PViz collects, why, and how long it is kept.</p>}>
      <section>
        <h2>1. What we collect</h2>
        <ul>
          <li><strong>Account:</strong> your email address, a hash of your password (never the password itself), whether your email is verified, and when the account was created.</li>
          <li><strong>Sign-in with GitHub or Google:</strong> the provider’s account identifier and your verified email address. We do not request access to your repositories.</li>
          <li><strong>Sign-up network prefix:</strong> a shortened form of the IP address you signed up from, used to limit abuse.</li>
          <li><strong>Access token (private repositories only):</strong> if you analyze a private repository, the token you provide. It is used only to download that repository for that analysis, kept encrypted for a few hours at most, and deleted when the analysis ends or is canceled. It is not stored in our database, our logs or your browser.</li>
          <li><strong>Your analyses:</strong> the repository addresses and branches you submit, the status and measurements of each analysis, its results and slices, and records of your usage against limits.</li>
          <li><strong>Verification checks:</strong> sign-up, password reset, the feedback form and, after repeated failed sign-ins, sign-in use a Cloudflare Turnstile check. The check runs in your browser; our server then confirms its result with Cloudflare, sending the check’s one-time token and your IP address.</li>
          <li><strong>Feedback messages:</strong> the name, email address and message you send through the feedback form, delivered to us by email (the site does not store a copy), and what you send us by email directly.</li>
          <li><strong>Technical logs:</strong> request and error logs kept for security and troubleshooting. Security events in these logs (for example rate limits and failed verification checks) record a shortened network prefix of the IP address rather than the full address.</li>
        </ul>
      </section>
      <section>
        <h2>2. What we do not collect</h2>
        <ul>
          <li>No payment information: the service is free.</li>
          <li>No stored repository credentials: an access token you provide for a private repository is used only for that analysis and then deleted (see section 3).</li>
          <li>Your code and results are not sent to any AI or language-model service.</li>
        </ul>
      </section>
      <section>
        <h2>3. How your repository is handled</h2>
        <p>
          The repository is downloaded to temporary storage, analyzed without running its code, and the download is
          deleted when the analysis ends. The results are stored so you can download them.
        </p>
        <p>
          For a private repository, the access token you provide is encrypted and held only while the analysis waits and
          runs (a few hours at most), then deleted when it ends or is canceled. It is sent only to the host of that repository (GitHub, GitLab or Bitbucket), to download the
          repository. The results of a private repository are stored and deleted like any others and are visible only to
          your account.
        </p>
      </section>
      <section>
        <h2>4. How long we keep data</h2>
        <ul>
          <li>Analysis results and slices: deleted automatically after the retention period shown on each analysis.</li>
          <li>Sign-up network prefix: cleared after 30 days.</li>
          <li>Account, analysis records and usage records: kept while your account exists.</li>
          <li>Technical logs: kept for a limited time for security and troubleshooting.</li>
        </ul>
      </section>
      <section>
        <h2>5. Who processes data for us</h2>
        <p>
          We use providers for hosting, file storage, network delivery and email delivery. Cloudflare provides the
          Turnstile verification check and processes the data it needs for that check under its own privacy policy.
          If you choose to sign in with GitHub or Google, that provider processes your sign-in under its own policy.
          We do not sell personal data.
        </p>
      </section>
      <section>
        <h2>6. Cookies</h2>
        <p>
          PViz uses a secure, HTTP-only session cookie to keep you signed in, and a short-lived cookie during GitHub or
          Google sign-in. The Cloudflare verification check may store data in your browser that it needs to run. No
          advertising cookies are used.
        </p>
      </section>
      <section>
        <h2>7. Your choices</h2>
        <ul>
          <li>You can change your password and sign out of every session from your account page.</li>
          <li>To access, correct or delete your data or your account, email <a className="text-emerald-300 underline underline-offset-4" href={`mailto:${SUPPORT_EMAIL}`}>{SUPPORT_EMAIL}</a>.</li>
        </ul>
      </section>
    </LegalDoc>
  );
}
