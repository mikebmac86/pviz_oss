// SPDX-License-Identifier: AGPL-3.0-only
// lib/heroSlideTypes.ts — the home page slideshow's data (lib/heroSlides.generated.ts, written by
// dev/le01/website/make_hero_slides.py from real demo analyses).

type Base = {
  /** The demo page this slide comes from. */
  demoId: string;
  /** owner/name of the analysed repository. */
  repo: string;
  title: string;
  caption: string;
};

export type CycleSlide = Base & {
  kind: "cycle";
  data: {
    files: number;
    total: number;
    links: number;
    /** Positions on a unit square (the ring). */
    nodes: { label: string; x: number; y: number; degree: number }[];
    edges: [number, number][];
    /** The most-linked files, most first: numbered on the ring and named in the list beside it. */
    labelled: number[];
    /** The files of the repository that are not in the cycle (drawn as faint dots). */
    others: number;
  };
};

export type ResolutionSlide = Base & {
  kind: "resolution";
  data: {
    total: number;
    inRepoPct: number;
    scope: string;
    parts: { id: "resolved" | "external" | "ambiguous" | "unresolved" | "dynamic"; label: string; count: number }[];
  };
};

export type TreemapSlide = Base & {
  kind: "treemap";
  data: {
    sloc: number;
    files: number;
    width: number;
    height: number;
    /** Percent of the lines that are in test files (found by folder and file names, so approximate). */
    testsPct: number;
    /** `kind`: a folder is "tests" when most of its lines are in test files. */
    cells: { label: string; sloc: number; pct: number; kind: "src" | "tests"; x: number; y: number; w: number; h: number }[];
  };
};

export type HubsSlide = Base & {
  kind: "hubs";
  data: { total: number; items: { file: string; importers: number }[] };
};

export type BlastSlide = Base & {
  kind: "blast";
  data: {
    file: string;
    name: string;
    direct: number;
    /** Files a change to `file` can reach (it excludes the file itself). */
    transitive: number;
    /** Every file of the repository. */
    total: number;
    /** For every file, how many files a change to it can reach, largest first. */
    reach: number[];
    /** Where `file` sits in `reach`. */
    rank: number;
    /** Files that can reach at least half of the repository, and files nothing depends on. */
    mostCount: number;
    noneCount: number;
  };
};

export type RoutesSlide = Base & {
  kind: "routes";
  data: {
    /** Routes in the inventory, and those whose path and handler are exact (the ones drawn). */
    total: number;
    mapped: number;
    verbs: { GET: number; POST: number; other: number };
    /** The busiest controllers, one HTTP verb per route. */
    controllers: { name: string; verbs: string[] }[];
    moreControllers: number;
    /** One route followed from its path to its handler and file. */
    example: { method: string; path: string; handler: string; file: string };
  };
};

export type HeroSlide = CycleSlide | ResolutionSlide | TreemapSlide | HubsSlide | BlastSlide | RoutesSlide;
