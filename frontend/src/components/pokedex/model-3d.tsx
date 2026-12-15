"use client";

import { Pause, Play, RotateCcw, Rotate3d, Sparkles, Sword, Undo2, Volume2, Wind } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { MOVE_MS, REST, addPose, idlePose, movePose, type Move, type Pose } from "@/components/pokedex/motion";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { loadModelViewer } from "@/lib/model-viewer";
import { assetUrl, type PokemonMedia } from "@/lib/api";
import { glbImages, textureKey, transferPalette } from "@/lib/glb";
import { MAX_RETRIES, holdsFirstFrame, loadedEmpty, modelOrientation, withAttempt } from "@/lib/model-fixes";
import { prefersReducedMotion, typeColor } from "@/lib/pokemon-style";

interface ModelTextureSlot {
  texture: { source: { createThumbnail(width: number, height: number): Promise<string> } } | null;
  setTexture(texture: unknown): void;
}

interface ModelMaterial {
  name: string;
  pbrMetallicRoughness: { baseColorTexture: ModelTextureSlot | null };
}

/** The parts of the <model-viewer> element we drive from React. */
interface ModelViewerElement extends HTMLElement {
  availableAnimations: string[];
  animationName: string | undefined;
  paused: boolean;
  currentTime: number;
  cameraOrbit: string;
  cameraTarget: string;
  model?: { materials: ModelMaterial[] };
  play(options?: { repetitions?: number }): void;
  pause(): void;
  jumpCameraToGoal(): void;
  resetTurntableRotation(theta?: number): void;
  getCameraOrbit(): { theta: number; phi: number; radius: number };
  getCameraTarget(): { x: number; y: number; z: number };
  createTexture(uri: string): Promise<unknown>;
}

type Status = "loading" | "ready" | "failed";

const IDLE = /idle|wait|breath|default motion/i;

/**
 * Model files name animations however their author did: "Chariard_dizzy",
 * "pm0150_00_00_00010_defaultidle01", "model_skeleton|001aidle", "Armature|ArmatureAction".
 * Make them readable; the raw name stays the value used to play it.
 */
export function animationLabel(raw: string): string {
  // Unity exports end every clip in "|Base Layer" (Moltres): the clip's name is before it.
  let s = raw.replace(/\|base layer$/i, "").split("|").pop() ?? raw;
  s = s.replace(/^pm\d+(?:_\d+)+_/, "").replace(/\.\d+$/, "").replace(/_loop$/i, "").replace(/^\d+/, "");
  if (/^(armature ?action|take \d+|action|animation)$/i.test(s)) return "Default motion";
  s = s.replace(/^[A-Z][a-z]+_(?=[a-z])/, ""); // "Chariard_dizzy" -> "dizzy"
  s = s.replace(/^a(?=idle)/, ""); // "aidle" -> "idle"
  s = s.replace(/^default(?=[a-z])/, "default ").replace(/^battle(?=[a-z])/, "battle ");
  s = s.replace(/([a-z])(\d+)$/i, "$1 $2").replace(/_/g, " ").trim();
  return s ? s[0].toUpperCase() + s.slice(1) : raw;
}

/**
 * Interactive 3D model (fan-made Pokémon 3D API .glb files) via Google's <model-viewer>.
 * Client-only: the web component touches `window`, so it's imported in an effect. One shared WebGL
 * renderer serves every <model-viewer>, so switching Pokémon doesn't pile up GL contexts.
 * Every model moves: built-in animations when it has them, procedural motion always (motion.ts).
 */
export function PokemonModel3D({
  name,
  types,
  media,
}: {
  name: string;
  types: string[];
  media: PokemonMedia | null | undefined; // undefined: still loading
}) {
  const [defined, setDefined] = useState(false);
  const [shiny, setShiny] = useState(false);
  const [attempt, setAttempt] = useState(0); // bumped by "Try again" to remount a failed model
  const retry = useCallback(() => setAttempt((n) => n + 1), []); // stable: the load effect depends on it
  const [spin, setSpin] = useState(() => !prefersReducedMotion());
  const color = typeColor(types[0]);
  const second = typeColor(types[1] ?? types[0]);

  useEffect(() => {
    let live = true;
    loadModelViewer().then(() => live && setDefined(true));
    return () => {
      live = false;
    };
  }, []);

  // Shiny: its own model, or (when that file is broken) the regular model with the shiny textures.
  const recolorFrom = assetUrl(shiny && !media?.model_3d_shiny_url ? media?.model_3d_shiny_textures_url : null);
  const src = assetUrl(shiny && media?.model_3d_shiny_url ? media.model_3d_shiny_url : media?.model_3d_url);
  const canShiny = Boolean(media?.model_3d_shiny_url || media?.model_3d_shiny_textures_url);
  const poster = (shiny ? media?.sprite_home_shiny : media?.sprite_home) ?? media?.artwork_url ?? undefined;

  return (
    <div className="relative flex h-full min-h-[22rem] flex-col overflow-hidden">
      {/* Type-coloured spotlight and floor glow behind the model. */}
      <div
        aria-hidden
        className="pointer-events-none absolute inset-0"
        style={{
          background: `radial-gradient(60% 55% at 50% 42%, ${color}40 0%, ${second}18 40%, transparent 72%),
            radial-gradient(40% 9% at 50% 86%, ${color}55 0%, transparent 100%)`,
        }}
      />
      <div className="relative min-h-0 flex-1">
        {src && defined ? (
          // key: a fresh element per model (and per recolour), so no state leaks between them.
          <Viewer
            key={`${src}|${recolorFrom ?? ""}|${attempt}`}
            src={withAttempt(src, attempt)}
            autoRetry={attempt < MAX_RETRIES}
            recolorFrom={recolorFrom ?? null}
            poster={poster}
            name={name}
            spin={spin}
            onRetry={retry}
          />
        ) : (
          <Placeholder media={media} name={name} note={media === undefined || src ? "Loading 3D model…" : "No 3D model for this Pokémon yet."} />
        )}
      </div>
      <div className="relative flex flex-wrap items-center justify-center gap-1.5 px-3 pb-3">
        {canShiny && (
          <ToggleButton
            on={shiny}
            onClick={() => setShiny((s) => !s)}
            label={shiny ? "Show regular colours" : "Show shiny colours"}
            icon={<Sparkles />}
            text="Shiny"
          />
        )}
        <ToggleButton
          on={spin}
          onClick={() => setSpin((s) => !s)}
          label={spin ? "Stop rotating" : "Rotate automatically"}
          icon={<Rotate3d />}
          text="Spin"
        />
        {media?.cry_url && <CryButton url={media.cry_url} name={name} />}
      </div>
    </div>
  );
}

function Viewer({
  src,
  recolorFrom,
  poster,
  name,
  spin,
  onRetry,
  autoRetry,
}: {
  src: string;
  autoRetry: boolean;
  recolorFrom: string | null;
  poster: string | undefined;
  name: string;
  spin: boolean;
  onRetry: () => void;
}) {
  const ref = useRef<ModelViewerElement>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [animations, setAnimations] = useState<string[]>([]);
  const [animation, setAnimation] = useState<string>("");
  const [playing, setPlaying] = useState(false);
  const camera = useRef<{ orbit: string; target: string } | null>(null);
  const move = useRef<{ kind: Move; start: number } | null>(null);
  // Read by the motion loop without restarting it.
  const playingRef = useRef(false);
  const spinRef = useRef(spin);
  const baseYaw = useRef(0); // degrees; our own auto-rotate, so sway and twirls add on top
  useEffect(() => {
    playingRef.current = playing;
    spinRef.current = spin;
  }, [playing, spin]);

  // Load: pick an animation, freeze the framing (so scale changes from procedural motion don't
  // make the camera re-zoom), and paint shiny textures when this is a recolour.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const controller = new AbortController();
    let revoke = () => {};
    const onLoad = async () => {
      if (loadedEmpty(el)) {
        // A cached failed download: try again under a fresh URL, or give up visibly.
        if (autoRetry) onRetry();
        else setStatus("failed");
        return;
      }
      const orbit = el.getCameraOrbit();
      const target = el.getCameraTarget();
      camera.current = {
        orbit: `${orbit.theta}rad ${orbit.phi}rad ${orbit.radius}m`,
        target: `${target.x}m ${target.y}m ${target.z}m`,
      };
      el.cameraOrbit = camera.current.orbit;
      el.cameraTarget = camera.current.target;

      if (recolorFrom) {
        try {
          const textures = await glbImages(recolorFrom, controller.signal);
          revoke = textures.revoke;
          const materials = el.model?.materials ?? [];
          const isEye = (m: ModelMaterial) => /^(eye|iris)/.test(textureKey(m.name));
          // Body parts: take the shiny texture. Remember (regular, shiny) pairs to learn the colour shift.
          const pairs: { from: string; to: string }[] = [];
          for (const material of materials.filter((m) => !isEye(m))) {
            const url = textures.images.get(textureKey(material.name));
            const slot = material.pbrMetallicRoughness.baseColorTexture;
            if (!url || !slot) continue;
            const regular = await slot.texture?.source.createThumbnail(512, 256);
            if (regular) pairs.push({ from: regular, to: url });
            slot.setTexture(await el.createTexture(url));
          }
          // Eyes: keep the regular eye (the shiny rip splits the iris into its own texture, so its
          // eye texture alone renders blank white eyes) but shift the skin around it to shiny.
          for (const material of materials.filter(isEye)) {
            const slot = material.pbrMetallicRoughness.baseColorTexture;
            const regular = await slot?.texture?.source.createThumbnail(1024, 1024);
            if (!slot || !regular || pairs.length === 0) continue;
            const recoloured = await transferPalette(pairs, regular);
            slot.setTexture(await el.createTexture(recoloured));
          }
        } catch {
          // Keep the regular colours rather than fail the model.
        }
      }

      const names = el.availableAnimations ?? [];
      setAnimations(names);
      if (names.length > 0 && holdsFirstFrame(src)) {
        // Not really an idle (see lib/model-fixes): pose it on the first frame, which faces front.
        el.animationName = names[0];
        setAnimation(names[0]);
        el.play();
        el.pause();
        el.currentTime = 0;
      } else if (names.length > 0) {
        // Loop an idle-style animation if there is one. Attacks (Pikachu's Thunderbolt leap)
        // only play when asked, or the model jumps out of frame on load.
        const idle = names.find((n) => IDLE.test(animationLabel(n)));
        el.animationName = idle ?? names[0];
        setAnimation(idle ?? names[0]);
        if (idle && !prefersReducedMotion()) {
          el.play();
          setPlaying(true);
        }
      }
      setStatus("ready");
    };
    const onError = () => (autoRetry ? onRetry() : setStatus("failed"));
    el.addEventListener("load", onLoad);
    el.addEventListener("error", onError);
    return () => {
      controller.abort();
      revoke();
      el.removeEventListener("load", onLoad);
      el.removeEventListener("error", onError);
    };
  }, [recolorFrom, src, autoRetry, onRetry]);

  // Procedural motion: one rAF loop turns the turntable and sets the CSS transform every frame.
  useEffect(() => {
    const el = ref.current;
    if (!el || status !== "ready") return;
    const still = prefersReducedMotion();
    const started = performance.now();
    let last = started;
    let frame = 0;
    const tick = (now: number) => {
      if (spinRef.current && !still) baseYaw.current = (baseYaw.current + 18 * ((now - last) / 1000)) % 360;
      last = now;
      // Idle breathing/sway only when no built-in animation is running and motion is welcome.
      let pose: Pose = still || playingRef.current ? REST : idlePose((now - started) / 1000);
      const current = move.current;
      if (current) {
        const t = (now - current.start) / MOVE_MS[current.kind];
        if (t >= 1) move.current = null;
        else pose = addPose(pose, movePose(current.kind, t));
      }
      el.resetTurntableRotation(((baseYaw.current + pose.yaw) * Math.PI) / 180);
      const shift = pose.pitch * 0.8; // leaning in reads as moving toward / away from the viewer
      el.style.transform =
        `translateY(${(shift - pose.lift).toFixed(1)}px) rotate(${pose.roll.toFixed(2)}deg) ` +
        `scale(${pose.scaleX.toFixed(4)}, ${pose.scaleY.toFixed(4)})`;
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [status]);

  const doMove = useCallback((kind: Move) => {
    move.current = { kind, start: performance.now() };
  }, []);

  // A click (not a drag to orbit) on the model makes it hop.
  const press = useRef<{ x: number; y: number; at: number } | null>(null);
  const onPointerDown = (e: React.PointerEvent) => {
    press.current = { x: e.clientX, y: e.clientY, at: performance.now() };
  };
  const onPointerUp = (e: React.PointerEvent) => {
    const p = press.current;
    press.current = null;
    if (p && Math.hypot(e.clientX - p.x, e.clientY - p.y) < 5 && performance.now() - p.at < 300) doMove("hop");
  };

  const choose = (value: string) => {
    const el = ref.current;
    if (!el) return;
    el.animationName = value;
    setAnimation(value);
    el.play();
    setPlaying(true);
  };
  const togglePlay = () => {
    const el = ref.current;
    if (!el) return;
    if (el.paused) el.play();
    else el.pause();
    setPlaying(!el.paused);
  };
  const resetCamera = () => {
    const el = ref.current;
    if (!el || !camera.current) return;
    el.cameraOrbit = camera.current.orbit;
    el.cameraTarget = camera.current.target;
    baseYaw.current = 0;
    el.resetTurntableRotation(0);
    el.jumpCameraToGoal();
  };

  if (status === "failed") {
    return (
      <div className="flex h-full min-h-[18rem] flex-col items-center justify-center gap-3">
        <p className="text-sm text-dust">The 3D model didn&apos;t load.</p>
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RotateCcw />
          Try again
        </Button>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col">
      <model-viewer
        ref={ref}
        src={src}
        orientation={modelOrientation(src)}
        poster={poster}
        alt={`3D model of ${name}. Click it to make it hop.`}
        camera-controls
        touch-action="pan-y"
        interaction-prompt="none"
        camera-orbit="0deg 75deg auto"
        shadow-intensity={1.1}
        shadow-softness={0.9}
        exposure={1.05}
        environment-image="neutral"
        loading="eager"
        onPointerDown={onPointerDown}
        onPointerUp={onPointerUp}
        className={`block h-full min-h-[18rem] w-full flex-1 origin-[50%_82%] cursor-grab [--poster-color:transparent] focus-visible:outline-2 focus-visible:outline-cyan ${
          // Hidden until ready, so a recolour never flashes the regular colours first.
          status === "ready" ? "opacity-100" : "opacity-0"
        }`}
      />
      {status === "loading" && (
        <p role="status" className="pointer-events-none absolute inset-x-0 top-1/2 text-center text-sm text-dust">
          Loading 3D model…
        </p>
      )}
      <div className="flex flex-wrap items-center justify-center gap-1.5 px-3 pb-1.5">
        {animations.length > 0 && (
          <>
            <Select value={animation} onValueChange={choose}>
              <SelectTrigger size="sm" className="w-[10rem]" aria-label="Built-in animation">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {animations.map((a) => (
                  <SelectItem key={a} value={a}>
                    {animationLabel(a)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <IconButton label={playing ? "Pause animation" : "Play animation"} onClick={togglePlay}>
              {playing ? <Pause /> : <Play />}
            </IconButton>
          </>
        )}
        <ToggleButton onClick={() => doMove("hop")} label="Hop" icon={<Undo2 className="rotate-90" />} text="Hop" />
        <ToggleButton onClick={() => doMove("attack")} label="Attack lunge" icon={<Sword />} text="Attack" />
        <ToggleButton onClick={() => doMove("twirl")} label="Twirl" icon={<Wind />} text="Twirl" />
        <IconButton label="Reset camera" onClick={resetCamera}>
          <RotateCcw />
        </IconButton>
      </div>
    </div>
  );
}

function Placeholder({ media, name, note }: { media: PokemonMedia | null | undefined; name: string; note: string }) {
  const art = media?.sprite_home ?? media?.artwork_url;
  return (
    <div className="flex h-full min-h-[18rem] flex-col items-center justify-center gap-3">
      {art && (
        // eslint-disable-next-line @next/next/no-img-element -- placeholder while the 3D model loads
        <img src={art} alt={name} className="h-40 w-40 object-contain opacity-60 drop-shadow-[0_12px_24px_rgba(0,0,0,0.5)]" />
      )}
      <p className="max-w-xs px-4 text-center text-sm text-dust">{note}</p>
    </div>
  );
}

function CryButton({ url, name }: { url: string; name: string }) {
  const audio = useRef<HTMLAudioElement | null>(null);
  return (
    <ToggleButton
      onClick={() => {
        audio.current ??= new Audio(url);
        audio.current.currentTime = 0;
        audio.current.volume = 0.5;
        void audio.current.play().catch(() => undefined);
      }}
      label={`Play ${name}'s cry`}
      icon={<Volume2 />}
      text="Cry"
    />
  );
}

function ToggleButton({
  on,
  onClick,
  label,
  icon,
  text,
}: {
  on?: boolean; // omitted for one-shot actions (no pressed state)
  onClick: () => void;
  label: string;
  icon: React.ReactNode;
  text: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="sm"
          onClick={onClick}
          aria-pressed={on}
          aria-label={label}
          className={on ? "bg-white/[0.1] text-starlight" : "text-dust"}
        >
          {icon}
          {text}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

function IconButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button variant="ghost" size="icon" onClick={onClick} aria-label={label} className="text-dust">
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}
