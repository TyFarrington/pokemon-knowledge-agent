"use client";

import { Dices, RefreshCcw, Wand2 } from "lucide-react";
import { useId, useState } from "react";

import { PokedexList } from "@/components/pokedex/pokedex-list";
import { Portrait, TypePill } from "@/components/pokedex/pokemon-card";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { TypeIcon } from "@/components/type-icon";
import type { PokemonListItem } from "@/lib/api";
import type { BattleAI, BattleSide, Training } from "@/lib/battle";
import { dexNumber } from "@/lib/pokemon-format";
import { STAT_LABELS, titleCase } from "@/lib/pokemon-style";

export interface Setup {
  id: number | null;
  level: number;
  training: Training;
  ai: BattleAI;
  moves: string[]; // empty: automatic
}

const TRAINING_LABELS: Record<Training, string> = { wild: "Wild (untrained)", trained: "Trained", maxed: "Maxed out" };
const AI_LABELS: Record<BattleAI, string> = { smart: "Smart", strongest: "Strongest move", random: "Random" };

/** One corner of the battle: pick a Pokémon, then set it up like in the games. */
export function SideSetup({
  corner,
  pokemon,
  setup,
  side,
  onChange,
  locked,
}: {
  corner: 0 | 1;
  pokemon: PokemonListItem[];
  setup: Setup;
  side: BattleSide | null; // resolved by the server (stats at level, the four moves)
  onChange: (next: Partial<Setup>) => void;
  locked: boolean; // while a fight plays
}) {
  const levelId = useId();
  const [picking, setPicking] = useState(setup.id === null);
  const chosen = pokemon.find((p) => p.id === setup.id);
  const accent = corner === 0 ? "#FF5A5A" : "#4F8CFF";
  const title = corner === 0 ? "Red corner" : "Blue corner";

  const random = () => {
    const p = pokemon[Math.floor(Math.random() * pokemon.length)];
    onChange({ id: p.id, moves: [] });
    setPicking(false);
  };

  return (
    <section aria-label={title} className="flex min-h-0 flex-col">
      <header className="flex items-center gap-2 px-4 pt-4 pb-2">
        <span aria-hidden className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: accent, boxShadow: `0 0 10px ${accent}` }} />
        <h2 className="flex-1 font-display text-lg font-bold text-starlight">{title}</h2>
        <Button variant="ghost" size="sm" onClick={random} disabled={locked} className="text-dust">
          <Dices />
          Random
        </Button>
      </header>

      {picking || !chosen ? (
        <div className="h-[24rem] shrink-0">
          <PokedexList
            pokemon={pokemon}
            selectedId={setup.id}
            onSelect={(id) => {
              onChange({ id, moves: [] });
              setPicking(false);
            }}
          />
        </div>
      ) : (
        <div className="space-y-4 px-4 pb-5">
          <div className="flex items-center gap-3">
            <Portrait item={chosen} size={56} />
            <div className="min-w-0 flex-1">
              <p className="text-xs text-dust tabular-nums">{dexNumber(chosen.id)}</p>
              <p className="truncate font-display text-xl font-bold text-starlight">{titleCase(chosen.name)}</p>
              <div className="mt-1 flex gap-1">
                {chosen.types.map((t) => (
                  <TypePill key={t} type={t} small />
                ))}
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => setPicking(true)} disabled={locked}>
              Change
            </Button>
          </div>

          <div>
            <label htmlFor={levelId} className="mb-1 flex items-center justify-between text-sm text-dust">
              Level <span className="font-display text-base font-bold text-starlight tabular-nums">{setup.level}</span>
            </label>
            <input
              id={levelId}
              type="range"
              min={1}
              max={100}
              value={setup.level}
              disabled={locked}
              onChange={(e) => onChange({ level: Number(e.target.value), moves: [] })}
              className="w-full accent-cyan"
            />
          </div>

          <div className="grid grid-cols-2 gap-2">
            <Select value={setup.training} onValueChange={(v) => onChange({ training: v as Training })} disabled={locked}>
              <SelectTrigger size="sm" className="w-full" aria-label="Training">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(TRAINING_LABELS).map(([id, label]) => (
                  <SelectItem key={id} value={id}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={setup.ai} onValueChange={(v) => onChange({ ai: v as BattleAI })} disabled={locked}>
              <SelectTrigger size="sm" className="w-full" aria-label="How it picks moves">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(AI_LABELS).map(([id, label]) => (
                  <SelectItem key={id} value={id}>
                    AI: {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <h3 className="font-display text-[15px] font-semibold text-starlight">Moves</h3>
              {setup.moves.length > 0 ? (
                <Button variant="ghost" size="xs" onClick={() => onChange({ moves: [] })} disabled={locked} className="text-dust">
                  <Wand2 />
                  Auto-pick
                </Button>
              ) : (
                <span className="text-xs text-dust">Auto-picked for this matchup</span>
              )}
            </div>
            {side && <p className="-mt-1 mb-2 text-xs text-dust">{side.learnset_note}</p>}
            {side ? (
              <ul className="space-y-1.5">
                {[0, 1, 2, 3].map((slot) => {
                  // Struggle (no usable move) isn't in the learnset, so show it as a placeholder.
                  const current = side.moves[slot]?.name === "struggle" ? undefined : side.moves[slot];
                  // Some Pokémon learn fewer than four moves the simulator can use (Metapod: Harden).
                  const nothingLeft = slot >= side.learnset.filter((m) => m.supported).length;
                  return (
                    <li key={slot}>
                      <Select
                        value={current?.name ?? ""}
                        disabled={locked || (nothingLeft && !current)}
                        onValueChange={(name) => {
                          const names = side.moves.map((m) => m.name);
                          names[slot] = name;
                          onChange({ moves: [...new Set(names)] });
                        }}
                      >
                        <SelectTrigger size="sm" className="w-full" aria-label={`Move ${slot + 1}`}>
                          <SelectValue
                            placeholder={nothingLeft ? (slot === 0 ? "Struggle only" : "No other move it can use") : "Empty"}
                          />
                        </SelectTrigger>
                        <SelectContent>
                          {[...side.learnset]
                            .sort((a, b) => Number(b.supported) - Number(a.supported) || a.name.localeCompare(b.name))
                            .map((m) => (
                              <SelectItem key={m.name} value={m.name} disabled={!m.supported}>
                                <TypeIcon type={m.type} size={16} />
                                {titleCase(m.name)}
                                <span className="ml-auto pl-2 text-xs text-dust tabular-nums">
                                  {!m.supported
                                    ? "not simulated"
                                    : m.power
                                      ? `${m.power} pow`
                                      : m.damage_class === "status"
                                        ? "status"
                                        : "fixed damage"}
                                </span>
                              </SelectItem>
                            ))}
                        </SelectContent>
                      </Select>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-sm text-dust">Pick both Pokémon to see their moves.</p>
            )}
            {side && <ShortLearnset side={side} />}
          </div>

          {side && (
            <div>
              <h3 className="mb-1.5 flex items-baseline justify-between font-display text-[15px] font-semibold text-starlight">
                Stats at level {side.level}
                <span className="font-sans text-xs font-normal text-dust">{TRAINING_LABELS[side.training]}</span>
              </h3>
              <ul className="space-y-1">
                {Object.entries(STAT_LABELS).map(([key, label]) => {
                  const value = side.stats[key as keyof BattleSide["stats"]];
                  const top = Math.max(...Object.values(side.stats)) * 1.1;
                  return (
                    <li key={key} className="grid grid-cols-[4.25rem_2.25rem_1fr] items-center gap-2 text-sm">
                      <span className="text-dust">{label}</span>
                      <span className="text-right text-starlight tabular-nums">{value}</span>
                      <span className="h-1.5 overflow-hidden rounded-full bg-white/[0.06]">
                        <span className="block h-full rounded-full" style={{ width: `${(value / top) * 100}%`, backgroundColor: accent }} />
                      </span>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {locked && (
            <p className="flex items-center gap-1.5 text-xs text-dust">
              <RefreshCcw className="size-3" aria-hidden /> Setup is locked while the fight plays.
            </p>
          )}
        </div>
      )}
    </section>
  );
}

/** Explains empty move slots when a Pokémon has fewer than four moves the simulator can use. */
function ShortLearnset({ side }: { side: BattleSide }) {
  const usable = side.learnset.filter((m) => m.supported);
  if (usable.length >= 4) return null;
  const skipped = side.learnset.filter((m) => !m.supported).map((m) => titleCase(m.name));
  const name = titleCase(side.name);
  const list = usable.map((m) => titleCase(m.name)).join(" and ");
  return (
    <p className="mt-2 rounded-lg bg-white/[0.04] px-3 py-2 text-xs text-dust">
      {usable.length === 0
        ? `${name} has no move the simulator can use, so it can only Struggle.`
        : `${name} only learns ${list} here, so the other slots stay empty.`}
      {skipped.length > 0 && ` ${skipped.join(", ")} isn't simulated.`}
    </p>
  );
}
