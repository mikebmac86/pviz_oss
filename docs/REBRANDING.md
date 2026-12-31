# Running a fork under your own name

The license lets you modify and run PViz. [`TRADEMARK.md`](../TRADEMARK.md) asks that a modified copy that others use
carries its own name and logo. This page lists where the PViz identity lives, so that doing so is a short job. It was
written from the code as it stands; the name is not yet kept in one place, so search for it after you have made the changes
below.

## Logo and artwork

- `frontend/public/brand/`: the logo files (`pviz-tile.svg`, `pviz-tile-small.svg`, `pviz-glyph-on-dark.svg`,
  `pviz-glyph-on-light.svg`) and the social-sharing image (`share.png`). Replace them with your own files under the same
  names, or change the paths below.
- `frontend/components/PVizMark.tsx`: chooses `pviz-tile.svg` or `pviz-tile-small.svg` by size.
- `frontend/lib/seo.ts`: points the sharing image at `/brand/share.png`.
- `dev/brand/make_brand_assets.py` and `dev/brand/make_light_theme.py`: generate the artwork and the light theme CSS
  (`frontend/app/theme-light.css`); use or discard them.

## Name, address and text in the site

- `frontend/app/layout.tsx`: the page title, description and the site address (`metadataBase`, `https://pvizgenerator.com`).
- `frontend/lib/faqContent.tsx`: the FAQ text and the support address (`SUPPORT_EMAIL`).
- `frontend/components/about/AboutContent.tsx`, `frontend/content/blog/`, `frontend/public/showcases/`: the About page,
  the blog posts and the showcase reports, which are written about PViz. They are under CC-BY-4.0 (see
  [`NOTICE`](../NOTICE)); keep the credit, or replace them.
- `frontend/lib/demoData.generated.ts`, `demoArchive.generated.ts`, `demoVisuals.generated.ts`: generated from the demo
  bundles in `frontend/public/demos`, and they carry the logo path. Regenerate them if you change the demos.
- The site's terms and privacy pages describe the hosted service at pvizgenerator.com. If you run a service, write your own.

## Email

- `backend/services/emailer.py`: the layout of the sign-up and password mails, including the heading and footer text.
  The sender, host and credentials come from the SMTP settings in the environment (`PVIZ_SMTP_*`), not from the code.

## Settings

Public addresses and the API address come from environment variables (for example `NEXT_PUBLIC_API_BASE_URL` and
`NEXT_PUBLIC_SITE_URL`); the deployment files are under `deploy/`. Set your own, and change the host names in
`deploy/caddy/` if you use it.

## Keep, and do not keep

- Keep the license and notice files (`LICENSE`, `NOTICE`, `LICENSES/`) and the copyright notices in source files.
- If you run a modified version for other people over a network, the AGPL (section 13) requires you to offer them its
  source. Link to your own repository from your site.
- Do not keep the PViz name or logo as the identity of your service.
