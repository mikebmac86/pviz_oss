// SPDX-License-Identifier: AGPL-3.0-only
// lib/seo.ts — what a page needs to be shared well.
//
// app/opengraph-image.png gives every page a share picture, but a page that sets its own `openGraph` replaces the layout's
// whole object, picture included (blog posts, showcases). Those pages name this image, at a stable URL, themselves.
// The file is made by dev/brand/make_brand_assets.py.
export const SHARE_IMAGE = {
  url: "/brand/share.png",
  width: 1200,
  height: 630,
  alt: "PViz: give your AI the structure of your codebase",
};
