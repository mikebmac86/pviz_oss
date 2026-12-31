// SPDX-License-Identifier: AGPL-3.0-only
// app/robots.ts
import type { MetadataRoute } from "next";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: "/",
    },
    sitemap: "https://pvizgenerator.com/sitemap.xml", 
  };
}
