"use client";

import type { Core } from "cytoscape";
import { startTransition, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { TYPE_COLORS } from "@/lib/pokemon-style";

type Blob = { type: string; points: { id: string; x: number; y: number }[] };
type View = { pan: { x: number; y: number }; zoom: number; dim: boolean };

const RADIUS = 72; // model units around each Pokémon; neighbours' discs merge into one region
/** How often moving nodes re-shape the regions. They're soft and blurred, so a short lag is invisible. */
const RESHAPE_MS = 120;

/** Each type's region: the Pokémon of that type that are shown (dual types count toward both). */
function readBlobs(cy: Core): Blob[] {
  const byType = new Map<string, { id: string; x: number; y: number }[]>();
  cy.nodes('[kind = "pokemon"]').forEach((n) => {
    if (n.hasClass("hidden")) return;
    const { x, y } = n.position();
    for (const t of (n.data("types") as string[] | undefined) ?? []) {
      if (cy.getElementById(`type:${t}`).hasClass("muted")) continue; // outside the type filter
      byType.set(t, [...(byType.get(t) ?? []), { id: n.id(), x, y }]);
    }
  });
  return [...byType].map(([type, points]) => ({ type, points }));
}

/** A cheap fingerprint of what readBlobs depends on, to skip re-shaping when nothing moved. */
function blobKey(cy: Core): number {
  let h = 0;
  cy.nodes('[kind = "pokemon"], [kind = "type"]').forEach((n) => {
    const { x, y } = n.position();
    const flags = (n.hasClass("hidden") ? 1 : 0) + (n.hasClass("muted") ? 2 : 0);
    h = (Math.imul(h, 31) + Math.round(x)) | 0;
    h = (Math.imul(h, 31) + Math.round(y)) | 0;
    h = (Math.imul(h, 31) + flags) | 0;
  });
  return h;
}

/**
 * Type territories: a soft, blurred region in each type's color behind its Pokémon, so clusters
 * read as areas instead of being inferred from dots. Drawn as an SVG under the Cytoscape canvas.
 *
 * Panning and zooming only move the drawing (set straight on the SVG each frame, outside React);
 * the regions are re-shaped at most every RESHAPE_MS, and only when nodes actually moved, as a
 * low-priority update. Updating React state on every Cytoscape frame instead starved other updates:
 * a click on a node in the network view didn't select it until the graph stopped redrawing.
 */
export function Territories({ cy, enabled }: { cy: Core | null; enabled: boolean }) {
  const [blobs, setBlobs] = useState<Blob[] | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const groupRef = useRef<SVGGElement>(null);
  const viewRef = useRef<View>({ pan: { x: 0, y: 0 }, zoom: 1, dim: false });

  const applyView = useCallback(() => {
    const { pan, zoom, dim } = viewRef.current;
    groupRef.current?.setAttribute("transform", `translate(${pan.x} ${pan.y}) scale(${zoom})`);
    if (svgRef.current) svgRef.current.style.opacity = dim ? "0.25" : "1";
  }, []);

  useEffect(() => {
    if (!cy || cy.destroyed() || !enabled) return; // see "Destroyed instances" in cytoscape-canvas
    let frame = 0;
    let timer = 0;
    let lastKey: number | null = null;
    let lastShaped = 0;
    const reshape = () => {
      timer = 0;
      if (cy.destroyed()) return;
      lastShaped = performance.now();
      const next = readBlobs(cy);
      startTransition(() => setBlobs(next));
    };
    const read = () => {
      frame = 0;
      if (cy.destroyed()) return;
      viewRef.current = { pan: { ...cy.pan() }, zoom: cy.zoom(), dim: cy.nodes(".faded").nonempty() };
      applyView();
      const key = blobKey(cy);
      if (key === lastKey) return;
      lastKey = key;
      if (!timer) timer = window.setTimeout(reshape, Math.max(0, RESHAPE_MS - (performance.now() - lastShaped)));
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(read);
    };
    schedule();
    cy.on("render", schedule);
    return () => {
      if (!cy.destroyed()) cy.off("render", schedule);
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      setBlobs(null);
    };
  }, [cy, enabled, applyView]);

  // A fresh SVG (first shapes, or turned back on) starts at the current pan, zoom and dimming.
  useLayoutEffect(() => {
    if (blobs) applyView();
  }, [blobs, applyView]);

  if (!enabled || !blobs) return null;
  return (
    <svg
      ref={svgRef}
      aria-hidden
      className="pointer-events-none absolute inset-0 h-full w-full transition-opacity duration-300"
    >
      <defs>
        <filter id="territory-blur" x="-50%" y="-50%" width="200%" height="200%">
          <feGaussianBlur stdDeviation={28} />
        </filter>
      </defs>
      <g ref={groupRef}>
        {blobs.map((b) => (
          // Group opacity (not per-circle) so overlapping discs of one type don't stack darker.
          <g key={b.type} fill={TYPE_COLORS[b.type]} opacity={0.08} filter="url(#territory-blur)">
            {b.points.map((p) => (
              <circle key={p.id} cx={p.x} cy={p.y} r={RADIUS} />
            ))}
          </g>
        ))}
      </g>
    </svg>
  );
}
