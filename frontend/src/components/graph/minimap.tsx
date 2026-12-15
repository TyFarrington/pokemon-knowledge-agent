"use client";

import type { Core } from "cytoscape";
import { useEffect, useRef } from "react";

import { HOLO } from "@/lib/pokemon-style";

const WIDTH = 188;
const HEIGHT = 124;
const PAD = 8;

/**
 * Lightweight overview map: visible nodes as dots plus the current viewport rectangle.
 * Drawn by hand instead of cytoscape-navigator, which re-renders a full graph snapshot
 * (~5k edges) on every change.
 */
export function Minimap({ cy }: { cy: Core | null }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!cy || cy.destroyed() || !canvas) return; // see "Destroyed instances" in cytoscape-canvas
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = WIDTH * dpr;
    canvas.height = HEIGHT * dpr;
    ctx.scale(dpr, dpr);

    let frame = 0;
    let transform = { scale: 1, ox: 0, oy: 0 };

    const draw = () => {
      frame = 0;
      if (cy.destroyed()) return;
      const nodes = cy.nodes().not(".hidden").not('[kind = "guide"]');
      if (nodes.empty()) return;
      const bb = nodes.boundingBox();
      const scale = Math.min((WIDTH - PAD * 2) / bb.w, (HEIGHT - PAD * 2) / bb.h);
      const ox = PAD + (WIDTH - PAD * 2 - bb.w * scale) / 2 - bb.x1 * scale;
      const oy = PAD + (HEIGHT - PAD * 2 - bb.h * scale) / 2 - bb.y1 * scale;
      transform = { scale, ox, oy };

      ctx.clearRect(0, 0, WIDTH, HEIGHT);
      nodes.forEach((n) => {
        const { x, y } = n.position();
        const faded = n.hasClass("faded");
        ctx.globalAlpha = faded ? 0.15 : n.data("kind") === "pokemon" ? 0.9 : 0.6;
        ctx.fillStyle = n.hasClass("focus") ? HOLO.cyan : n.data("color");
        const r = n.data("kind") === "pokemon" ? 1.8 : 1.2;
        ctx.beginPath();
        ctx.arc(ox + x * scale, oy + y * scale, r, 0, Math.PI * 2);
        ctx.fill();
      });

      const ext = cy.extent();
      ctx.globalAlpha = 1;
      ctx.strokeStyle = HOLO.cyan;
      ctx.lineWidth = 1.25;
      ctx.strokeRect(ox + ext.x1 * scale, oy + ext.y1 * scale, ext.w * scale, ext.h * scale);
    };
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(draw);
    };

    const panTo = (event: PointerEvent) => {
      const rect = canvas.getBoundingClientRect();
      const mx = (event.clientX - rect.left - transform.ox) / transform.scale;
      const my = (event.clientY - rect.top - transform.oy) / transform.scale;
      cy.pan({ x: cy.width() / 2 - mx * cy.zoom(), y: cy.height() / 2 - my * cy.zoom() });
    };
    const onDown = (event: PointerEvent) => {
      canvas.setPointerCapture(event.pointerId);
      panTo(event);
    };
    const onMove = (event: PointerEvent) => {
      if (canvas.hasPointerCapture(event.pointerId)) panTo(event);
    };

    cy.on("viewport position add remove style", schedule);
    canvas.addEventListener("pointerdown", onDown);
    canvas.addEventListener("pointermove", onMove);
    schedule();
    return () => {
      cancelAnimationFrame(frame);
      if (!cy.destroyed()) cy.off("viewport position add remove style", schedule);
      canvas.removeEventListener("pointerdown", onDown);
      canvas.removeEventListener("pointermove", onMove);
    };
  }, [cy]);

  return (
    <canvas
      ref={canvasRef}
      style={{ width: WIDTH, height: HEIGHT }}
      className="glass block cursor-crosshair rounded-[14px]"
      aria-hidden
      title="Overview map: click or drag to move around"
    />
  );
}
