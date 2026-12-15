"use client";

import { useEffect, useState } from "react";

import type { Arena } from "@/components/battle/arenas";

const CORNER = ["#FF5A5A", "#4F8CFF"] as const;

/**
 * The battle backdrop: a location's background image (or the built-in Holo stage) with a
 * platform glow per corner. Switching location crossfades: the new backdrop fades in over the
 * old one, which is then dropped. Purely decorative (aria-hidden).
 */
export function ArenaStage({ arena }: { arena: Arena }) {
  const [layers, setLayers] = useState<Arena[]>([arena]);
  // A new location: stack it on top of the current one (React's "adjust state while rendering").
  if (layers[layers.length - 1].id !== arena.id) setLayers([...layers.slice(-1), arena]);

  // Once the fade has finished, drop the old backdrop.
  useEffect(() => {
    if (layers.length < 2) return;
    const timer = setTimeout(() => setLayers((current) => current.slice(-1)), 750);
    return () => clearTimeout(timer);
  }, [layers]);

  return (
    <div aria-hidden className="pointer-events-none absolute inset-0">
      {layers.map((a, i) => (
        <div
          key={a.id}
          className={`absolute inset-0 ${i > 0 ? "animate-[arena-fade_700ms_ease-out_both] motion-reduce:animate-none" : ""}`}
        >
          {a.image ? <ImageBackdrop src={a.image} /> : <HoloBackdrop />}
        </div>
      ))}
      {[0, 1].map((side) => (
        <div
          key={side}
          className={`absolute bottom-[6%] h-[13%] w-[34%] rounded-[50%] ${side === 0 ? "left-[8%]" : "right-[8%]"}`}
          style={{
            background: `radial-gradient(closest-side, ${CORNER[side]}55, ${CORNER[side]}14 70%, transparent)`,
            boxShadow: `0 0 40px -8px ${CORNER[side]}66`,
          }}
        />
      ))}
    </div>
  );
}

function ImageBackdrop({ src }: { src: string }) {
  return (
    <>
      <div className="absolute inset-0 bg-cover bg-center" style={{ backgroundImage: `url(${src})` }} />
      {/* Dim the top a little so the HP boxes and turn counter stay readable. */}
      <div className="absolute inset-0 bg-gradient-to-b from-void/45 via-transparent to-void/20" />
    </>
  );
}

function HoloBackdrop() {
  return (
    <>
      <div className="absolute inset-0" style={{ background: "radial-gradient(120% 75% at 50% 0%, #26336f 0%, #141a42 45%, #070a1a 100%)" }} />
      <div className="absolute inset-x-0 bottom-0 h-1/2 bg-gradient-to-t from-cyan/[0.12] to-transparent" />
      <div
        className="absolute inset-x-[-25%] bottom-0 h-[46%] origin-bottom [transform:perspective(520px)_rotateX(64deg)]"
        style={{
          backgroundImage:
            "linear-gradient(rgba(92,225,230,.16) 1px, transparent 1px), linear-gradient(90deg, rgba(92,225,230,.16) 1px, transparent 1px)",
          backgroundSize: "52px 52px",
          maskImage: "linear-gradient(to top, black 30%, transparent)",
        }}
      />
    </>
  );
}
