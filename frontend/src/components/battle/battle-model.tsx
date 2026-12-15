"use client";

import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";

import { MOVE_MS, REST, addPose, idlePose, movePose, type Move, type Pose } from "@/components/pokedex/motion";
import { loadModelViewer } from "@/lib/model-viewer";
import { MAX_RETRIES, holdsFirstFrame, loadedEmpty, modelOrientation, withAttempt } from "@/lib/model-fixes";
import { prefersReducedMotion } from "@/lib/pokemon-style";

interface ModelViewerElement extends HTMLElement {
  loaded: boolean;
  availableAnimations: string[];
  animationName: string | undefined;
  currentTime: number;
  play(): void;
  pause(): void;
  resetTurntableRotation(theta?: number): void;
}

export interface BattleModelHandle {
  /** Play a whole-body move (attack lunges toward the opponent, hit recoils, faint stays down). */
  move(kind: Move): void;
}

// Moltres' "bd_appearloop" isn't one: it only turns a helper node (its idle is baked, models3d.ADD_IDLE).
const IDLE = /idle|wait|breath|armature ?action|take \d+|^action$|^animation$/i;

/**
 * A 3D battler: the Pokédex model, turned to face its opponent (`facing` +1 = right, -1 = left),
 * breathing while idle and driven by the battle playback through `move()`.
 */
export const BattleModel = forwardRef<BattleModelHandle, { src: string | null; poster?: string; name: string; facing: 1 | -1; fainted: boolean }>(
  function BattleModel({ src, poster, name, facing, fainted }, handle) {
    const ref = useRef<ModelViewerElement>(null);
    const [ready, setReady] = useState(false);
    const [defined, setDefined] = useState(false);
    const [attempt, setAttempt] = useState(0); // retries a failed download under a fresh URL
    const current = useRef<{ kind: Move; start: number } | null>(null);
    const down = useRef(false);

    useEffect(() => {
      let live = true;
      loadModelViewer().then(() => live && setDefined(true));
      return () => {
        live = false;
      };
    }, []);

    useEffect(() => {
      down.current = fainted;
    }, [fainted]);

    useImperativeHandle(handle, () => ({
      move(kind) {
        current.current = { kind, start: performance.now() };
        if (kind === "hit") {
          ref.current?.animate(
            [{ filter: "brightness(1)" }, { filter: "brightness(2.4) saturate(0.4)" }, { filter: "brightness(1)" }],
            { duration: 320 },
          );
        }
      },
    }));

    // On load: loop an idle-style built-in animation if the model has one.
    useEffect(() => {
      const el = ref.current;
      if (!el) return;
      const onLoad = () => {
        if (loadedEmpty(el as unknown as { model?: { materials: unknown[] } })) {
          if (attempt < MAX_RETRIES) setAttempt((n) => n + 1);
          return;
        }
        const names = el.availableAnimations ?? [];
        if (names.length > 0 && holdsFirstFrame(src)) {
          // Not really an idle (see lib/model-fixes): hold its first frame, which faces front.
          el.animationName = names[0];
          el.play();
          el.pause();
          el.currentTime = 0;
        } else {
          const idle = names.find((n) => IDLE.test(n.split("|").pop() ?? n));
          if (idle && !prefersReducedMotion()) {
            el.animationName = idle;
            el.play();
          }
        }
        setReady(true);
      };
      const onError = () => attempt < MAX_RETRIES && setAttempt((n) => n + 1);
      el.addEventListener("load", onLoad);
      el.addEventListener("error", onError);
      return () => {
        el.removeEventListener("load", onLoad);
        el.removeEventListener("error", onError);
      };
    }, [defined, src, attempt]);

    // Motion loop: face the opponent, breathe, play moves; a fainted battler stays down.
    useEffect(() => {
      const el = ref.current;
      if (!el || !ready) return;
      const still = prefersReducedMotion();
      const started = performance.now();
      let frame = 0;
      const tick = (now: number) => {
        let pose: Pose = still || down.current ? REST : idlePose((now - started) / 1000);
        const c = current.current;
        if (c) {
          const t = Math.min(1, (now - c.start) / MOVE_MS[c.kind]);
          pose = addPose(pose, movePose(c.kind, t));
          if (t >= 1 && c.kind !== "faint") current.current = null;
        } else if (down.current) {
          pose = addPose(REST, movePose("faint", 1));
        }
        el.resetTurntableRotation(((facing * 58 + pose.yaw) * Math.PI) / 180);
        el.style.transform =
          `translate(${(facing * pose.shiftX).toFixed(1)}px, ${(pose.pitch * 0.8 - pose.lift).toFixed(1)}px) ` +
          `rotate(${(facing * pose.roll).toFixed(2)}deg) scale(${pose.scaleX.toFixed(4)}, ${pose.scaleY.toFixed(4)})`;
        el.style.opacity = down.current && !(c && c.kind === "faint") ? "0.25" : "1";
        frame = requestAnimationFrame(tick);
      };
      frame = requestAnimationFrame(tick);
      return () => cancelAnimationFrame(frame);
    }, [ready, facing]);

    if (!src || !defined) {
      return (
        <div className="grid h-full place-items-center">
          {poster && (
            // eslint-disable-next-line @next/next/no-img-element -- placeholder while the 3D model loads
            <img src={poster} alt={name} className="h-32 w-32 object-contain opacity-60" />
          )}
        </div>
      );
    }
    return (
      <model-viewer
        key={`${src}|${attempt}`}
        ref={ref}
        src={withAttempt(src, attempt)}
        orientation={modelOrientation(src)}
        poster={poster}
        alt={`3D model of ${name}`}
        interaction-prompt="none"
        camera-orbit="0deg 78deg 135%"
        shadow-intensity={1.2}
        shadow-softness={0.8}
        exposure={1.05}
        environment-image="neutral"
        loading="eager"
        className={`pointer-events-none block h-full w-full origin-[50%_82%] [--poster-color:transparent] transition-opacity ${
          ready ? "" : "opacity-0"
        }`}
      />
    );
  },
);
