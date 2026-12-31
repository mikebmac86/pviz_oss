// SPDX-License-Identifier: AGPL-3.0-only
// components/home/SlideArt.tsx — one drawing for each kind of slideshow slide. All are plain SVG on a 400 x 280 canvas,
// drawn from the generated data (lib/heroSlides.generated.ts); nothing here is typed in by hand.
import { CycleArt } from "@/components/home/CycleArt";
import { H, W, n, tail } from "@/components/home/slideShared";
import type { BlastSlide, HeroSlide, HubsSlide, ResolutionSlide, RoutesSlide, TreemapSlide } from "@/lib/heroSlideTypes";

export { tail };

// ------------------------------------------------------------------------------------------------ resolution
const PART_FILL: Record<string, string> = {
  resolved: "fill-emerald-400",
  external: "fill-slate-500",
  ambiguous: "fill-amber-400",
  unresolved: "fill-rose-400",
  dynamic: "fill-violet-400",
};

const COUNTED = ["resolved", "ambiguous", "unresolved"] as const;

/** "<1%" instead of a misleading "0%" for a share that exists but is small. */
function share(count: number, whole: number): string {
  const p = (100 * count) / whole;
  return p > 0 && p < 1 ? "<1%" : `${Math.round(p)}%`;
}

// The percentage is resolved / (resolved + ambiguous + unresolved): calls that could reach the repository's own code.
// Calls into libraries and calls chosen at run time are not part of it, so the bar does not include them either.
function Resolution({ s }: { s: ResolutionSlide }) {
  const { parts, inRepoPct } = s.data;
  const counted = COUNTED.map((id) => parts.find((p) => p.id === id)!);
  const left = parts.filter((p) => !(COUNTED as readonly string[]).includes(p.id));
  const inRepo = counted.reduce((a, p) => a + p.count, 0);
  const bar = W - 40;
  const segments = counted.reduce<{ id: string; x: number; w: number }[]>((acc, p) => {
    const prev = acc[acc.length - 1];
    acc.push({ id: p.id, x: prev ? prev.x + prev.w : 20, w: Math.max(2, (p.count / inRepo) * bar) });
    return acc;
  }, []);
  return (
    <g>
      <text x={20} y={52} className="fill-emerald-300 text-[46px] font-semibold">
        {inRepoPct}%
      </text>
      <text x={20} y={72} className="fill-slate-300 text-[12px]">
        of the {n(inRepo)} calls that could reach repository code
      </text>
      {segments.map((g) => (
        <rect key={g.id} x={g.x} y={88} width={g.w} height={24} className={PART_FILL[g.id]} />
      ))}
      {counted.map((p, i) => (
        <g key={p.id} transform={`translate(20 ${142 + i * 22})`}>
          <rect width={10} height={10} y={-9} rx={2} className={PART_FILL[p.id]} />
          <text x={18} className="fill-slate-200 text-[12px]">
            {p.label}
          </text>
          <text x={W - 72} textAnchor="end" className="fill-slate-200 font-mono text-[12px]">
            {n(p.count)}
          </text>
          <text x={W - 20} textAnchor="end" className="fill-slate-400 font-mono text-[11px]">
            {share(p.count, inRepo)}
          </text>
        </g>
      ))}
      <line x1={20} x2={W - 20} y1={214} y2={214} className="stroke-slate-700" />
      <text x={20} y={232} className="fill-slate-500 text-[10.5px]">
        Not part of the percentage
      </text>
      {left.map((p, i) => (
        <g key={p.id} transform={`translate(20 ${249 + i * 16})`}>
          <rect width={8} height={8} y={-8} rx={2} className={PART_FILL[p.id]} />
          <text x={16} className="fill-slate-400 text-[11px]">
            {p.label}
          </text>
          <text x={W - 20} textAnchor="end" className="fill-slate-400 font-mono text-[11px]">
            {n(p.count)}
          </text>
        </g>
      ))}
    </g>
  );
}

// ------------------------------------------------------------------------------------------------ treemap
// A box is a folder; its area is its lines of code. Most boxes are too small to hold a name, so every box is numbered and
// a ranked list on the right names them all. Colour carries one idea: green is source, indigo is test code. The numbers in
// the boxes are literals (dark on green, white on indigo) because the boxes are mid-tones in both themes; a palette
// variable would flip with the theme.
const SRC_FILL = ["fill-emerald-500", "fill-teal-500", "fill-cyan-500", "fill-emerald-600"];
const TEST_FILL = ["fill-indigo-500", "fill-violet-500", "fill-indigo-600", "fill-violet-600"];
const MAP = { x: 10, y: 12, w: 200, h: 256 };

function Treemap({ s }: { s: TreemapSlide }) {
  const { cells, width, height, testsPct, sloc } = s.data;
  const used = { src: 0, tests: 0 };
  const fills = cells.map((c) => {
    const family = c.kind === "tests" ? TEST_FILL : SRC_FILL;
    return family[used[c.kind]++ % family.length];
  });
  return (
    <g>
      {cells.map((c, i) => {
        const x = MAP.x + (c.x * MAP.w) / width;
        const y = MAP.y + (c.y * MAP.h) / height;
        const w = (c.w * MAP.w) / width;
        const h = (c.h * MAP.h) / height;
        return (
          <g key={c.label}>
            <rect x={x + 1} y={y + 1} width={Math.max(0, w - 2)} height={Math.max(0, h - 2)} rx={3} className={`${fills[i]} opacity-90`} />
            {w > 16 && h > 16 ? (
              <text x={x + 6} y={y + 14} className={`text-[9px] font-bold ${c.kind === "tests" ? "fill-[#fff]" : "fill-[#020617]"}`}>
                {i + 1}
              </text>
            ) : null}
          </g>
        );
      })}
      {testsPct >= 1 ? (
        <>
          <text x={226} y={44} className="fill-indigo-300 text-[28px] font-semibold">
            {testsPct}%
          </text>
          <text x={226} y={60} className="fill-slate-300 text-[10.5px]">
            of the lines are in test files
          </text>
        </>
      ) : (
        <>
          <text x={226} y={44} className="fill-emerald-300 text-[26px] font-semibold">
            {n(sloc)}
          </text>
          <text x={226} y={60} className="fill-slate-300 text-[10.5px]">
            lines of code
          </text>
        </>
      )}
      {cells.map((c, i) => {
        const y = 86 + i * 17.5;
        return (
          <g key={c.label}>
            <rect x={226} y={y - 8} width={9} height={9} rx={2} className={fills[i]} />
            <text x={241} y={y} className="fill-slate-400 font-mono text-[9.5px]">
              {i + 1}
            </text>
            <text x={258} y={y} className="fill-slate-200 font-mono text-[9.5px]">
              {tail(c.label, 16)}
            </text>
            <text x={W - 10} y={y} textAnchor="end" className="fill-slate-400 text-[9.5px]">
              {c.pct.toFixed(1)}%
            </text>
          </g>
        );
      })}
      <rect x={226} y={H - 18} width={9} height={9} rx={2} className="fill-emerald-500" />
      <text x={239} y={H - 10} className="fill-slate-400 text-[8.5px]">
        source
      </text>
      <rect x={278} y={H - 18} width={9} height={9} rx={2} className="fill-indigo-500" />
      <text x={291} y={H - 10} className="fill-slate-400 text-[8.5px]">
        mostly test files
      </text>
    </g>
  );
}

// ------------------------------------------------------------------------------------------------ hubs
function Hubs({ s }: { s: HubsSlide }) {
  const { items } = s.data;
  const max = Math.max(...items.map((i) => i.importers));
  return (
    <g>
      {items.map((it, i) => {
        const y = 22 + i * 40;
        const w = ((W - 40 - 36) * it.importers) / max;
        return (
          <g key={it.file}>
            <text x={20} y={y} className={`font-mono text-[11px] ${i === 0 ? "fill-emerald-300" : "fill-slate-300"}`}>
              {tail(it.file, 44)}
            </text>
            <rect x={20} y={y + 6} width={Math.max(2, w)} height={12} rx={2} className={i === 0 ? "fill-emerald-400" : "fill-slate-600"} />
            <text x={20 + Math.max(2, w) + 6} y={y + 16} className="fill-slate-200 font-mono text-[11px]">
              {it.importers}
            </text>
          </g>
        );
      })}
    </g>
  );
}

// ------------------------------------------------------------------------------------------------ blast radius
// How far a change travels: every file of the repository is a bar, as tall as the number of files a change to it can
// reach, tallest first. One named file is marked among them. The three counts underneath add up to every file.
function Blast({ s }: { s: BlastSlide }) {
  const d = s.data;
  const X0 = 20;
  const X1 = W - 20;
  const base = 192;
  const top = 128;
  const bw = (X1 - X0) / d.reach.length;
  const sx = X0 + d.rank * bw + bw / 2;
  const sy = base - (top * d.transitive) / d.total;
  const right = sx > W - 170;
  const some = d.total - d.mostCount - d.noneCount;
  const half = base - top / 2;
  const chips = [
    { n: d.mostCount, a: "files whose change reaches", b: "half the repo or more", c: "fill-teal-300" },
    { n: some, a: "files whose change reaches", b: "some, fewer than half", c: "fill-slate-300" },
    { n: d.noneCount, a: "files nothing depends on,", b: "so a change reaches none", c: "fill-slate-400" },
  ];
  return (
    <g>
      {d.reach.map((r, i) => {
        const h = Math.max((top * r) / d.total, 1.2);
        const cls = i === d.rank ? "fill-emerald-300" : r * 2 >= d.total ? "fill-teal-500" : r > 0 ? "fill-slate-500" : "fill-slate-700";
        return <rect key={i} x={X0 + i * bw} y={base - h} width={Math.max(bw - 0.35, 0.6)} height={h} className={cls} />;
      })}
      <line x1={sx} y1={sy - 2} x2={sx} y2={24} className="stroke-emerald-300" strokeWidth={1} />
      <text x={sx + (right ? -6 : 6)} y={28} textAnchor={right ? "end" : "start"} className="fill-emerald-300 font-mono text-[11px]">
        {d.name}
      </text>
      <text x={sx + (right ? -6 : 6)} y={42} textAnchor={right ? "end" : "start"} className="fill-slate-300 text-[10px]">
        a change here can reach {d.transitive} of {d.total} files
      </text>
      <line x1={X0} x2={X1} y1={half} y2={half} className="stroke-slate-600" strokeDasharray="3 3" strokeWidth={0.7} />
      <text x={X1} y={half - 3} textAnchor="end" className="fill-slate-400 text-[8.5px]">
        half the repository
      </text>
      <line x1={X0} x2={X1} y1={base} y2={base} className="stroke-slate-600" strokeWidth={0.8} />
      <text x={X0} y={base + 13} className="fill-slate-400 text-[9.5px]">
        each bar is one of the {d.total} files, the farthest-reaching first
      </text>
      {chips.map((c, i) => (
        <g key={i} transform={`translate(${20 + i * 124} 0)`}>
          <text y={238} className={`${c.c} text-[22px] font-semibold`}>
            {c.n}
          </text>
          <text y={252} className="fill-slate-400 text-[8.6px]">
            {c.a}
          </text>
          <text y={263} className="fill-slate-400 text-[8.6px]">
            {c.b}
          </text>
        </g>
      ))}
    </g>
  );
}

// ------------------------------------------------------------------------------------------------ routes
// The route map: a row per controller with a dot per route, coloured by HTTP verb, and one route followed from its path to
// the action that serves it. Only routes whose path and handler are exact are drawn, and the count says how many of all.
const METHOD_FILL: Record<string, string> = { GET: "fill-emerald-400", POST: "fill-sky-400", PUT: "fill-amber-400", PATCH: "fill-amber-400", DELETE: "fill-rose-400" };
const MAX_DOTS = 24;

function Routes({ s }: { s: RoutesSlide }) {
  const { mapped, total, verbs, controllers, moreControllers, example } = s.data;
  const bar = 360;
  const wGet = (bar * verbs.GET) / mapped;
  const wPost = (bar * verbs.POST) / mapped;
  return (
    <g>
      <text x={20} y={28} className="fill-emerald-300 text-[26px] font-semibold">
        {mapped}
      </text>
      <text x={24 + 15 * String(mapped).length} y={28} className="fill-slate-300 text-[11.5px]">
        of {total} routes traced to a controller action
      </text>
      <rect x={20} y={38} width={Math.max(0, wGet - 1)} height={9} className="fill-emerald-400" />
      <rect x={20 + wGet} y={38} width={Math.max(0, wPost - 1)} height={9} className="fill-sky-400" />
      <rect x={20 + wGet + wPost} y={38} width={Math.max(0, bar - wGet - wPost)} height={9} className="fill-amber-400" />
      <text x={22} y={59} className="fill-slate-400 text-[8.6px]">
        GET {verbs.GET}
      </text>
      <text x={22 + wGet} y={59} className="fill-slate-400 text-[8.6px]">
        POST {verbs.POST}
      </text>
      {verbs.other > 0 ? (
        <text x={W - 20} y={59} textAnchor="end" className="fill-slate-400 text-[8.6px]">
          PUT, PATCH, DELETE {verbs.other}
        </text>
      ) : null}
      {controllers.map((c, i) => {
        const y = 82 + i * 18;
        return (
          <g key={c.name}>
            <text x={20} y={y} className="fill-slate-200 font-mono text-[10px]">
              {tail(c.name, 15)}
            </text>
            {c.verbs.slice(0, MAX_DOTS).map((v, j) => (
              <circle key={j} cx={118 + j * 9} cy={y - 3.5} r={3.2} className={METHOD_FILL[v] ?? "fill-slate-400"} />
            ))}
            <text x={W - 20} y={y} textAnchor="end" className="fill-slate-400 text-[10px]">
              {c.verbs.length}
            </text>
          </g>
        );
      })}
      {moreControllers > 0 ? (
        <text x={20} y={82 + controllers.length * 18 + 2} className="fill-slate-500 text-[8.6px]">
          and {moreControllers} more controllers
        </text>
      ) : null}
      <rect x={12} y={H - 36} width={W - 24} height={28} rx={5} className="fill-slate-800" />
      <text x={20} y={H - 24} className="fill-slate-200 font-mono text-[10px]">
        <tspan className={METHOD_FILL[example.method] ?? "fill-slate-300"}>{example.method}</tspan> {tail(example.path, 22)} → {tail(example.handler, 34)}
      </text>
      <text x={20} y={H - 13} className="fill-slate-400 font-mono text-[8.6px]">
        {tail(example.file, 70)}
      </text>
    </g>
  );
}

// ------------------------------------------------------------------------------------------------ frame
export function SlideArt({ slide }: { slide: HeroSlide }) {
  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={slide.title} className="h-auto w-full">
      {slide.kind === "cycle" && <CycleArt s={slide} />}
      {slide.kind === "resolution" && <Resolution s={slide} />}
      {slide.kind === "treemap" && <Treemap s={slide} />}
      {slide.kind === "hubs" && <Hubs s={slide} />}
      {slide.kind === "blast" && <Blast s={slide} />}
      {slide.kind === "routes" && <Routes s={slide} />}
    </svg>
  );
}
