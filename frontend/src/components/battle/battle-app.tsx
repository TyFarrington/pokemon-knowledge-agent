"use client";

import { Dices, FastForward, MessageSquareText, Pause, Play, RotateCcw, Sparkles, StepForward, Swords, Trophy } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ArenaStage } from "@/components/battle/arena-stage";
import { ARENAS, arenaById } from "@/components/battle/arenas";
import { BattleModel, type BattleModelHandle } from "@/components/battle/battle-model";
import { SideSetup, type Setup } from "@/components/battle/side-setup";
import { TypeIcon } from "@/components/type-icon";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { assetUrl, fetchPokemonList, type PokemonListItem } from "@/lib/api";
import {
  predictBattle,
  prepareBattle,
  simulateBattle,
  type BattleAI,
  type BattleEvent,
  type BattleResponse,
  type BattleSide,
  type HeadToHead,
  type SideSetup as ApiSetup,
  type Training,
} from "@/lib/battle";
import { prefersReducedMotion, titleCase, typeColor } from "@/lib/pokemon-style";

const CORNER = ["#FF5A5A", "#4F8CFF"] as const;
const STATUS_BADGE: Record<string, string> = {
  paralysis: "PAR",
  burn: "BRN",
  poison: "PSN",
  toxic: "TOX",
  sleep: "SLP",
  freeze: "FRZ",
};

/** How long each event holds the stage at 1× speed. */
const HOLD_MS: Record<string, number> = {
  start: 700,
  switch_in: 700,
  turn: 350,
  move: 950,
  damage: 950,
  miss: 800,
  immune: 900,
  status: 900,
  status_end: 800,
  stat: 750,
  heal: 800,
  cant_move: 850,
  charge: 850,
  faint: 1300,
};

const defaultSetup = (
  id: number | null,
  level = 50,
  moves: string[] = [],
  training: Training = "trained",
  ai: BattleAI = "smart",
): Setup => ({ id, level, training, ai, moves });

const TRAININGS: readonly Training[] = ["wild", "trained", "maxed"];
const AIS: readonly BattleAI[] = ["strongest", "smart", "random"];
const oneOf = <T extends string>(options: readonly T[], value: string | null): T | undefined =>
  options.find((o) => o === value);

const toApi = (s: Setup): ApiSetup => ({
  pokemon: String(s.id),
  level: s.level,
  training: s.training,
  ai: s.ai,
  moves: s.moves,
});

interface Stage {
  hp: [number, number];
  status: [string | null, string | null];
  confused: [boolean, boolean];
  fainted: [boolean, boolean];
  turn: number;
}

/** The battle state after the first `count` events: a pure replay, so stepping and seeking are exact. */
function stageAt(result: BattleResponse, count: number): Stage {
  const stage: Stage = {
    hp: [result.sides[0].max_hp, result.sides[1].max_hp],
    status: [null, null],
    confused: [false, false],
    fainted: [false, false],
    turn: 0,
  };
  for (const e of result.events.slice(0, count)) {
    const side = e.side ?? 0;
    stage.turn = e.turn;
    if ((e.type === "damage" || e.type === "heal") && typeof e.data.hp === "number") stage.hp[side] = e.data.hp;
    if (e.type === "status") {
      if (e.data.status === "confusion") stage.confused[side] = true;
      else if (e.data.status !== "leech-seed") stage.status[side] = e.data.status as string;
    }
    if (e.type === "status_end") {
      if (e.data.status === "confusion") stage.confused[side] = false;
      else stage.status[side] = null;
    }
    if (e.type === "faint") stage.fainted[side] = true;
  }
  return stage;
}

/**
 * The battle simulator: two corners of setup around an arena where the two 3D models fight out a
 * seeded battle from the engine, event by event. Nothing is stored; the URL
 * (?left=25&right=94&llv=50&rlv=50&seed=7, plus lmv/rmv for chosen moves) is enough to replay a fight.
 */
export function BattleApp() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [pokemon, setPokemon] = useState<PokemonListItem[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [setups, setSetups] = useState<[Setup, Setup]>(() => [
    defaultSetup(
      numberParam(params.get("left")),
      numberParam(params.get("llv")) ?? 50,
      movesParam(params.get("lmv")),
      oneOf(TRAININGS, params.get("ltr")),
      oneOf(AIS, params.get("lai")),
    ),
    defaultSetup(
      numberParam(params.get("right")),
      numberParam(params.get("rlv")) ?? 50,
      movesParam(params.get("rmv")),
      oneOf(TRAININGS, params.get("rtr")),
      oneOf(AIS, params.get("rai")),
    ),
  ]);
  const [seed, setSeed] = useState(() => numberParam(params.get("seed")) ?? 1);
  const [place, setPlace] = useState(() => arenaById(params.get("place")).id);
  const arena = arenaById(place);
  const [runs, setRuns] = useState(100);
  const [sides, setSides] = useState<[BattleSide, BattleSide] | null>(null);
  const [result, setResult] = useState<BattleResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shown, setShown] = useState(0); // events played so far
  const [revealed, setRevealed] = useState(0); // furthest event reached: the log keeps those lines
  const [stopAt, setStopAt] = useState<number | null>(null); // replaying one turn: pause here
  const [prediction, setPrediction] = useState<HeadToHead | null>(null);
  const [predicting, setPredicting] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [fighting, setFighting] = useState(false);
  const models = [useRef<BattleModelHandle>(null), useRef<BattleModelHandle>(null)];
  const arenaRef = useRef<HTMLDivElement>(null);
  const logRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchPokemonList(controller.signal)
      .then(setPokemon)
      .catch((e: Error) => e.name !== "AbortError" && setListError(e.message));
    return () => controller.abort();
  }, []);

  // Keep the fight in the URL so it can be shared or reopened.
  useEffect(() => {
    const next = new URLSearchParams();
    if (setups[0].id) next.set("left", String(setups[0].id));
    if (setups[1].id) next.set("right", String(setups[1].id));
    // Chosen moves (empty = automatic) so links, including the chat's "Watch this fight", replay exactly.
    if (setups[0].moves.length) next.set("lmv", setups[0].moves.join(","));
    if (setups[1].moves.length) next.set("rmv", setups[1].moves.join(","));
    // Training and AI only when changed from the defaults, matching the agent's watch links.
    setups.forEach((s, i) => {
      const prefix = i === 0 ? "l" : "r";
      if (s.training !== "trained") next.set(`${prefix}tr`, s.training);
      if (s.ai !== "smart") next.set(`${prefix}ai`, s.ai);
    });
    next.set("llv", String(setups[0].level));
    next.set("rlv", String(setups[1].level));
    next.set("seed", String(seed));
    if (place !== "holo") next.set("place", place);
    router.replace(`${pathname}?${next}`, { scroll: false });
  }, [setups, seed, place, pathname, router]);

  // Resolve both sides (stats at level, moves) whenever the setup changes.
  const ready = setups[0].id !== null && setups[1].id !== null;
  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      prepareBattle(toApi(setups[0]), toApi(setups[1]), controller.signal)
        .then((r) => {
          setSides(r.sides);
          setError(null);
        })
        .catch((e: Error) => e.name !== "AbortError" && setError(e.message));
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [ready, setups]);

  const update = (side: 0 | 1, next: Partial<Setup>) => {
    setResult(null); // the old fight no longer matches the setup
    setPrediction(null);
    setPlaying(false);
    setSetups((s) => {
      const copy: [Setup, Setup] = [{ ...s[0] }, { ...s[1] }];
      copy[side] = { ...copy[side], ...next };
      // Changing a Pokémon re-picks the other side's automatic moves too (they depend on the foe).
      return copy;
    });
  };

  const fight = useCallback(
    async (nextSeed = seed) => {
      if (!ready) return;
      setFighting(true);
      setError(null);
      try {
        const r = await simulateBattle(toApi(setups[0]), toApi(setups[1]), nextSeed, runs);
        setResult(r);
        setSides(r.sides);
        setShown(0);
        setRevealed(0);
        setStopAt(null);
        setPlaying(true);
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setFighting(false);
      }
    },
    [ready, runs, seed, setups],
  );

  // Playback: hold each event, then advance; the new event drives the 3D models.
  const events = useMemo(() => result?.events ?? [], [result]);
  const finished = result !== null && shown >= events.length;
  const running = playing && !finished; // finishing simply ends playback, no state to reset
  useEffect(() => {
    if (!running || !result) return;
    const last = events[shown - 1];
    const hold = shown === 0 ? 300 : (HOLD_MS[last?.type] ?? 700) / speed;
    const timer = setTimeout(() => {
      const next = shown + 1;
      setShown(next);
      setRevealed((r) => Math.max(r, next));
      if (stopAt !== null && next >= stopAt) {
        setPlaying(false); // a replayed turn ends here
        setStopAt(null);
      }
    }, hold);
    return () => clearTimeout(timer);
  }, [running, shown, result, events, speed, stopAt]);

  // Animate the event that was just shown.
  useEffect(() => {
    if (!result || shown === 0) return;
    animate(result.events[shown - 1], models, arenaRef.current, result.sides);
    logRef.current?.querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- refs are stable
  }, [shown, result]);

  const stage = useMemo(() => (result ? stageAt(result, shown) : null), [result, shown]);
  const stepTurn = () => {
    if (!result) return;
    setPlaying(false);
    const next = events.findIndex((e, i) => i > shown && e.type === "turn");
    const to = next === -1 ? events.length : next;
    setShown(to);
    setRevealed((r) => Math.max(r, to));
  };

  /** Clicking a log line replays its whole turn from the top, then pauses. */
  const replayTurn = (index: number) => {
    const { turn } = events[index];
    const start = events.findIndex((e) => e.turn === turn);
    const end = events.findIndex((e, i) => i > index && e.turn > turn);
    setShown(start);
    setStopAt(end === -1 ? events.length : end);
    setPlaying(true);
  };

  const predict = async () => {
    if (setups[0].id === null || setups[1].id === null) return;
    setPredicting(true);
    try {
      setPrediction(await predictBattle(setups[0].id, setups[1].id));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPredicting(false);
    }
  };

  if (listError) {
    return (
      <main className="starfield grid flex-1 place-items-center p-6 text-center text-dust">
        <p>
          The battle simulator didn&apos;t load: {listError}. Start the backend with{" "}
          <code className="text-starlight">uv run uvicorn app.main:app</code> in backend/.
        </p>
      </main>
    );
  }

  const shownSides = result?.sides ?? sides;
  const locked = running;

  return (
    <main className="@container starfield flex min-h-0 min-w-0 flex-1">
      <div className="flex h-full w-full flex-col overflow-x-clip overflow-y-auto @3xl:grid @3xl:grid-cols-2 @3xl:content-start @6xl:grid-cols-[20rem_minmax(0,1fr)_20rem] @6xl:overflow-hidden">
        {/* Arena, controls and log: full width on top below 72rem, the middle column above it.
            overflow-x-clip: the stage's 16:9 minimum briefly outgrows the first layout pass,
            which flashed a horizontal scrollbar. */}
        <div className="flex min-w-0 flex-col overflow-x-clip @3xl:col-span-2 @6xl:order-2 @6xl:col-span-1 @6xl:min-h-0 @6xl:overflow-y-auto">
          <div className="px-4 pt-4">
            <div
              ref={arenaRef}
              className="relative aspect-[16/9] min-h-[18rem] overflow-hidden rounded-2xl border border-white/[0.08]"
            >
              <ArenaStage arena={arena} />
              <p className="absolute bottom-2 left-1/2 z-[1] -translate-x-1/2 rounded-full bg-void/60 px-3 py-0.5 text-[11px] text-dust">
                {arena.name}
              </p>
              {[0, 1].map((side) => {
                const s = shownSides?.[side];
                const chosen = pokemon?.find((p) => p.id === setups[side].id);
                return (
                  <div
                    key={side}
                    className={`absolute bottom-[3%] h-[78%] w-[46%] ${side === 0 ? "left-[2%]" : "right-[2%]"}`}
                  >
                    <BattleModel
                      ref={models[side]}
                      src={assetUrl(s?.media.model_3d_url ?? null)}
                      poster={s?.media.sprite_home ?? chosen?.portrait ?? undefined}
                      name={titleCase(s?.name ?? chosen?.name ?? "")}
                      facing={side === 0 ? 1 : -1}
                      fainted={Boolean(stage?.fainted[side])}
                    />
                  </div>
                );
              })}
              {[0, 1].map((side) =>
                shownSides ? (
                  <HpBox
                    key={side}
                    side={side as 0 | 1}
                    battler={shownSides[side]}
                    hp={stage?.hp[side] ?? shownSides[side].max_hp}
                    status={stage?.status[side] ?? null}
                    confused={stage?.confused[side] ?? false}
                  />
                ) : null,
              )}
              {stage && stage.turn > 0 && (
                <p className="absolute top-3 left-1/2 -translate-x-1/2 rounded-full bg-void/70 px-3 py-1 text-xs text-starlight tabular-nums">
                  Turn {stage.turn}
                </p>
              )}
              {!result && (
                <div className="absolute inset-0 grid place-items-center">
                  <Button
                    onClick={() => void fight()}
                    disabled={!ready || fighting}
                    className="h-12 rounded-2xl px-7 font-display text-lg font-bold shadow-[0_0_30px_-4px_var(--color-cyan)]"
                  >
                    <Swords />
                    {ready ? (fighting ? "Simulating…" : "Fight!") : "Pick two Pokémon"}
                  </Button>
                </div>
              )}
              {finished && result && <ResultCard result={result} />}
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-center gap-1.5 px-4 py-3">
            <Button variant="ghost" size="sm" onClick={() => { setStopAt(null); setPlaying(!running); }} disabled={!result || finished}>
              {running ? <Pause /> : <Play />}
              {running ? "Pause" : "Play"}
            </Button>
            <Button variant="ghost" size="sm" onClick={stepTurn} disabled={!result || finished}>
              <StepForward />
              Next turn
            </Button>
            <Button variant="ghost" size="sm" onClick={() => { setPlaying(false); setStopAt(null); setShown(events.length); setRevealed(events.length); }} disabled={!result || finished}>
              <FastForward />
              Skip to result
            </Button>
            <Button variant="ghost" size="sm" onClick={() => { setShown(0); setStopAt(null); setPlaying(true); }} disabled={!result}>
              <RotateCcw />
              Replay
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                const next = seed + 1;
                setSeed(next);
                void fight(next);
              }}
              disabled={!ready || fighting}
            >
              <Dices />
              New fight
            </Button>
            <Select value={String(speed)} onValueChange={(v) => setSpeed(Number(v))}>
              <SelectTrigger size="sm" className="w-[6.5rem]" aria-label="Playback speed">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[0.5, 1, 2, 4].map((s) => (
                  <SelectItem key={s} value={String(s)}>
                    {s}× speed
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={String(runs)} onValueChange={(v) => { setRuns(Number(v)); setResult(null); }}>
              <SelectTrigger size="sm" className="w-[8.5rem]" aria-label="Simulations for the win rate">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {[20, 100, 500].map((n) => (
                  <SelectItem key={n} value={String(n)}>
                    {n} simulations
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <span className="text-xs text-dust tabular-nums">Seed {seed}</span>
          </div>
          <div className="flex flex-wrap items-center justify-center gap-2 px-4 pb-3">
            <Select value={place} onValueChange={setPlace}>
              <SelectTrigger size="sm" className="w-[13rem]" aria-label="Battle location">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {ARENAS.map((a) => (
                  <SelectItem key={a.id} value={a.id}>
                    {a.type ? (
                      <TypeIcon type={a.type} size={16} />
                    ) : (
                      <span aria-hidden className="mx-1 h-2 w-2 rounded-full bg-cyan" />
                    )}
                    {a.name}
                    <span className="ml-auto pl-2 text-xs text-dust">{a.subtitle}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button variant="outline" size="sm" onClick={() => void predict()} disabled={!ready || predicting}>
              <Sparkles />
              {predicting ? "Predicting…" : "Predict"}
            </Button>
            {result && (
              <Button variant="outline" size="sm" asChild>
                <Link
                  href={`/?q=${encodeURIComponent(fightQuestion(result, setups))}`}
                  title="Opens chat with this fight's setup filled in. Sending it calls your chat model."
                >
                  <MessageSquareText />
                  Ask the agent about this fight
                </Link>
              </Button>
            )}
          </div>
          {prediction && <PredictionCard prediction={prediction} result={finished ? result : null} sides={shownSides} />}
          {error && <p role="alert" className="px-4 pb-2 text-center text-sm text-[#FF4D6D]">{error}</p>}

          <section aria-label="Battle log" className="mx-4 mb-4 rounded-2xl border border-white/[0.08] bg-void/60">
            <h2 className="border-b border-white/[0.06] px-4 py-2 font-display text-[15px] font-semibold text-starlight">Battle log</h2>
            <ol ref={logRef} aria-live="polite" className="max-h-64 space-y-1 overflow-y-auto px-4 py-3 text-sm @6xl:max-h-[22vh]">
              {!result && <li className="text-dust">Set up both corners and press Fight. The play-by-play shows up here.</li>}
              {events.slice(0, Math.max(shown, revealed)).map((e, i) =>
                e.type === "turn" ? (
                  e.turn > 0 && (
                    <li key={i} className="pt-1.5 text-xs font-semibold tracking-wide text-dust uppercase">
                      {e.text}
                    </li>
                  )
                ) : (
                  <li key={i} aria-current={i === shown - 1 ? "step" : undefined}>
                    {/* Lines replay their turn; ones past the playhead stay readable but dimmed. */}
                    <button
                      type="button"
                      onClick={() => replayTurn(i)}
                      title={`Replay turn ${e.turn}`}
                      className={`-mx-2 flex w-[calc(100%+1rem)] gap-2 rounded-lg px-2 py-0.5 text-left transition hover:bg-white/[0.06] focus-visible:outline-2 focus-visible:outline-cyan ${
                        i === shown - 1 ? "bg-white/[0.07]" : ""
                      } ${i >= shown ? "opacity-45" : ""}`}
                    >
                      {e.side !== null && <span aria-hidden className="mt-1.5 h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: CORNER[e.side] }} />}
                      <span className={e.type === "win" ? "font-semibold text-starlight" : "text-starlight/85"}>{e.text}</span>
                    </button>
                  </li>
                ),
              )}
            </ol>
          </section>
        </div>

        {[0, 1].map((side) =>
          pokemon ? (
            <div
              key={side}
              className={`min-w-0 border-white/[0.06] @6xl:min-h-0 @6xl:overflow-y-auto ${side === 0 ? "@6xl:order-1 @6xl:border-r" : "@6xl:order-3 @6xl:border-l"}`}
            >
              <SideSetup
                corner={side as 0 | 1}
                pokemon={pokemon}
                setup={setups[side]}
                side={sides?.[side] ?? null}
                onChange={(next) => update(side as 0 | 1, next)}
                locked={locked}
              />
            </div>
          ) : (
            <p key={side} className="p-4 text-sm text-dust">Loading Pokémon…</p>
          ),
        )}
      </div>
    </main>
  );
}

/** "earthquake,rock-slide" -> up to four move slugs; anything else is dropped. */
function movesParam(value: string | null): string[] {
  return (value ?? "")
    .split(",")
    .filter((m) => /^[a-z0-9-]{1,40}$/.test(m))
    .slice(0, 4);
}

function numberParam(value: string | null): number | null {
  return value && /^\d+$/.test(value) ? Number(value) : null;
}

/** Drive the 3D models and stage effects for one event. */
function animate(
  e: BattleEvent,
  models: { current: BattleModelHandle | null }[],
  arena: HTMLDivElement | null,
  sides: [BattleSide, BattleSide],
) {
  if (e.side === null) return;
  const model = models[e.side].current;
  const calm = prefersReducedMotion();
  if (e.type === "move" && e.data.damaging) {
    model?.move("attack");
    if (arena && !calm) launchOrb(arena, e.side, typeColor(e.data.move_type as string));
  } else if (e.type === "move") {
    model?.move("hop");
  } else if (e.type === "damage" && Number(e.data.amount) > 0) {
    setTimeout(() => model?.move("hit"), calm ? 0 : 280);
    if (arena && !calm && (e.data.crit || Number(e.data.effectiveness) > 1)) {
      arena.animate(
        [{ transform: "translate(0,0)" }, { transform: "translate(-6px,3px)" }, { transform: "translate(5px,-2px)" }, { transform: "translate(0,0)" }],
        { duration: 300, delay: 280 },
      );
    }
  } else if (e.type === "faint") {
    model?.move("faint");
    const cry = sides[e.side].media.cry_url;
    if (cry && !calm) void new Audio(cry).play().catch(() => undefined);
  } else if (e.type === "heal" || (e.type === "stat" && Number(e.data.change) > 0)) {
    model?.move("hop");
  } else if (e.type === "status") {
    model?.move("hit");
  } else if (e.type === "win") {
    setTimeout(() => model?.move("twirl"), 400);
  }
}

/** A type-coloured energy orb flying from the attacker to the defender. */
function launchOrb(arena: HTMLDivElement, from: number, color: string) {
  const orb = document.createElement("span");
  orb.setAttribute("aria-hidden", "true");
  Object.assign(orb.style, {
    position: "absolute",
    top: "48%",
    left: from === 0 ? "26%" : "74%",
    width: "34px",
    height: "34px",
    borderRadius: "9999px",
    background: `radial-gradient(circle, #fff 0%, ${color} 45%, transparent 72%)`,
    boxShadow: `0 0 26px 8px ${color}`,
    pointerEvents: "none",
    zIndex: "5",
  });
  arena.appendChild(orb);
  const distance = arena.clientWidth * 0.48 * (from === 0 ? 1 : -1);
  orb
    .animate(
      [
        { transform: "translate(-50%,-50%) scale(0.3)", opacity: 0 },
        { transform: "translate(-50%,-50%) scale(1)", opacity: 1, offset: 0.2 },
        { transform: `translate(calc(-50% + ${distance}px),-60%) scale(1.25)`, opacity: 1, offset: 0.85 },
        { transform: `translate(calc(-50% + ${distance}px),-60%) scale(2.2)`, opacity: 0 },
      ],
      { duration: 520, delay: 160, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards" },
    )
    .finished.finally(() => orb.remove());
}

function HpBox({
  side,
  battler,
  hp,
  status,
  confused,
}: {
  side: 0 | 1;
  battler: BattleSide;
  hp: number;
  status: string | null;
  confused: boolean;
}) {
  const pct = Math.max(0, (hp / battler.max_hp) * 100);
  const bar = pct > 50 ? "#3DDC97" : pct > 20 ? "#FFD95A" : "#FF4D6D";
  return (
    <div
      className={`absolute top-3 w-[min(15rem,44%)] rounded-xl border border-white/10 bg-void/80 px-3 py-2 backdrop-blur ${side === 0 ? "left-3" : "right-3"}`}
      style={{ boxShadow: `inset 3px 0 0 ${CORNER[side]}` }}
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate font-display text-[15px] font-bold text-starlight">{titleCase(battler.name)}</span>
        <span className="shrink-0 text-xs text-dust">Lv. {battler.level}</span>
      </div>
      <div className="mt-1.5 flex items-center gap-2">
        <span className="text-[10px] font-bold text-[#FFD95A]">HP</span>
        <span className="h-2 flex-1 overflow-hidden rounded-full bg-white/10">
          <span className="block h-full rounded-full transition-[width,background-color] duration-700 ease-out" style={{ width: `${pct}%`, backgroundColor: bar }} />
        </span>
      </div>
      <div className="mt-1 flex items-center justify-between gap-2 text-xs">
        <span className="flex gap-1">
          {status && (
            <span className="rounded bg-white/10 px-1.5 font-semibold text-starlight">{STATUS_BADGE[status] ?? status}</span>
          )}
          {confused && <span className="rounded bg-white/10 px-1.5 text-starlight">Confused</span>}
        </span>
        <span className="text-starlight tabular-nums">
          {hp} / {battler.max_hp}
        </span>
      </div>
    </div>
  );
}

function ResultCard({ result }: { result: BattleResponse }) {
  const { summary } = result;
  const winner = result.winner === null ? null : result.sides[result.winner];
  return (
    <div className="absolute inset-x-0 bottom-3 mx-auto w-[min(26rem,92%)] rounded-2xl border border-white/10 bg-void/90 p-4 backdrop-blur">
      <p className="flex items-center gap-2 font-display text-lg font-bold text-starlight">
        <Trophy className="size-5 text-[#FFD95A]" aria-hidden />
        {winner ? `${titleCase(winner.name)} wins in ${result.turns} turn${result.turns === 1 ? "" : "s"}!` : "It's a draw!"}
      </p>
      <p className="mt-2 text-xs text-dust">Across {summary.runs} simulated battles:</p>
      <div className="mt-1 flex h-3 overflow-hidden rounded-full bg-white/10" role="img" aria-label={`${summary.win_rate[0]}% vs ${summary.win_rate[1]}%`}>
        <span style={{ width: `${summary.win_rate[0]}%`, backgroundColor: CORNER[0] }} />
        <span className="flex-1" />
        <span style={{ width: `${summary.win_rate[1]}%`, backgroundColor: CORNER[1] }} />
      </div>
      <div className="mt-1 flex justify-between text-sm tabular-nums">
        <span className="text-starlight">
          {titleCase(result.sides[0].name)} {summary.win_rate[0]}%
        </span>
        {summary.draws > 0 && <span className="text-dust">{summary.draws} draws</span>}
        <span className="text-starlight">
          {summary.win_rate[1]}% {titleCase(result.sides[1].name)}
        </span>
      </div>
      <p className="mt-1 text-xs text-dust">Average length: {summary.average_turns} turns</p>
      {result.warnings?.map((w) => (
        <p key={w} role="note" className="mt-2 rounded-lg border border-[#FFD95A]/40 bg-[#FFD95A]/10 px-3 py-2 text-xs text-starlight">
          {w}
        </p>
      ))}
    </div>
  );
}

/**
 * The chat message behind "Ask the agent about this fight": only the fight's inputs (setups +
 * seed), never the log. The agent re-runs it with simulate_battle, which is deterministic by seed.
 */
function fightQuestion(result: BattleResponse, setups: [Setup, Setup]): string {
  const describe = (i: 0 | 1) => {
    const s = result.sides[i];
    const parts = [`level ${s.level}`];
    if (setups[i].moves.length) parts.push(`moves ${s.moves.map((m) => titleCase(m.name)).join(", ")}`);
    if (s.training !== "trained") parts.push(`${s.training} training`);
    if (s.ai !== "smart") parts.push(`${s.ai} AI`);
    return `${titleCase(s.name)} (${parts.join(", ")})`;
  };
  return (
    `Explain this fight from the Battle tab: ${describe(0)} vs ${describe(1)}, seed ${result.seed}, ` +
    `${result.summary.runs} runs. Re-run exactly this fight with simulate_battle and explain why it went ` +
    "the way it did: who moved first, which move decided it, how close it was, and what would change the result."
  );
}

/** Who should win on paper: fewer hits to KO wins; a tie goes to the faster side. Null: too close to call. */
function predictedWinner(h: HeadToHead): 0 | 1 | null {
  const hits = [h.pokemon_best_hit.hits_to_ko ?? Infinity, h.opponent_best_hit.hits_to_ko ?? Infinity];
  if (hits[0] !== hits[1]) return hits[0] < hits[1] ? 0 : 1;
  if (hits[0] === Infinity || h.pokemon_speed === h.opponent_speed) return null;
  return h.pokemon_speed > h.opponent_speed ? 0 : 1;
}

function PredictionCard({
  prediction: h,
  result,
  sides,
}: {
  prediction: HeadToHead;
  result: BattleResponse | null; // set once the fight has played out
  sides: [BattleSide, BattleSide] | null;
}) {
  const names = [titleCase(h.pokemon), titleCase(h.opponent)];
  const pick = predictedWinner(h);
  const hits = [h.pokemon_best_hit, h.opponent_best_hit];
  const offLevel = sides?.some((s) => s.level !== 50);
  const favoured = result && result.summary.win_rate[0] !== result.summary.win_rate[1]
    ? (result.summary.win_rate[0] > result.summary.win_rate[1] ? 0 : 1)
    : null;
  return (
    <section aria-label="Prediction" className="mx-4 mb-3 rounded-2xl border border-white/[0.08] bg-void/60 px-4 py-3 text-sm">
      <p className="flex items-center gap-2 font-display font-semibold text-starlight">
        <Sparkles className="size-4 text-cyan" aria-hidden />
        {pick === null ? "Too close to call" : `On paper: ${names[pick]} wins`}
      </p>
      <ul className="mt-1.5 space-y-0.5 text-starlight/85">
        {hits.map((hit, i) => (
          <li key={i} className="flex gap-2">
            <span aria-hidden className="mt-1.5 h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: CORNER[i] }} />
            <span>
              {names[i]}&apos;s best hit: {hit.move ? titleCase(hit.move) : "a same-type move"} ({hit.multiplier}×), about{" "}
              {Math.round(hit.damage_pct)}% per hit
              {hit.hits_to_ko ? `, KO in ${hit.hits_to_ko}` : ", no damage"}
            </span>
          </li>
        ))}
        <li className="text-dust">
          Base Speed {h.pokemon_speed} vs {h.opponent_speed}:{" "}
          {h.pokemon_speed === h.opponent_speed ? "a speed tie" : `${names[h.pokemon_speed > h.opponent_speed ? 0 : 1]} moves first`}
        </li>
      </ul>
      {result && (
        <p className="mt-2 text-starlight">
          {favoured === null
            ? "The simulations came out even."
            : favoured === pick
              ? `The prediction held: ${names[favoured]} won ${result.summary.win_rate[favoured]}% of ${result.summary.runs} simulations.`
              : `An upset: ${names[favoured]} won ${result.summary.win_rate[favoured]}% of ${result.summary.runs} simulations.`}
        </p>
      )}
      <p className="mt-1.5 text-xs text-dust">
        A level-50 estimate from base stats and each side&apos;s strongest Red/Blue/Yellow move (no crits, status or
        accuracy){offLevel ? "; your fight uses other levels" : ""}. Free: no model is called.
      </p>
    </section>
  );
}
