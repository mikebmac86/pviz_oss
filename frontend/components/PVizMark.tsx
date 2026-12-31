// SPDX-License-Identifier: AGPL-3.0-only
// components/PVizMark.tsx — the PViz logo tile (a binary tree on a dark tile, coloured by depth).
//
// Two drawings: the full tree has eight leaves, which run together into a bar below about 56 px, so smaller sizes
// get the reduced tree (heavier lines, bigger nodes). Both are plain SVG with their own background and border; do not
// wrap them in another coloured box. Source: dev/brand/make_brand_assets.py.
import Image from "next/image";

/** The size at which the full tree takes over from the reduced one. */
export const FULL_MASTER_MIN_PX = 56;

export function markSrc(size: number): string {
  return size >= FULL_MASTER_MIN_PX ? "/brand/pviz-tile.svg" : "/brand/pviz-tile-small.svg";
}

export function PVizMark({
  size,
  alt = "",
  priority = false,
  className = "",
}: {
  size: number;
  /** Empty when the name "PViz" is written next to the mark. */
  alt?: string;
  priority?: boolean;
  className?: string;
}) {
  // unoptimized: it is already a tiny vector, and the image optimizer does not serve SVG
  return <Image src={markSrc(size)} alt={alt} width={size} height={size} priority={priority} unoptimized className={`block ${className}`} />;
}
