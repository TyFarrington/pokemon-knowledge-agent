"use client";

import { RefreshCw, Search, Wrench } from "lucide-react";
import { useId, useMemo, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import type { AppSettings } from "@/lib/settings";

export interface ModelListResult {
  models: string[];
  message: string;
  /** Tool-use support per model, when the source reports it (LM Studio). Null when unknown. */
  toolUse: Set<string> | null;
}

/**
 * The models one source offers (a cloud provider, or one LM Studio server), each switchable for
 * chat. Enabled names are `${prefix}${model}`; the first enabled model is the default.
 */
export function ModelList({
  label,
  prefix,
  settings,
  result,
  loading,
  onRefresh,
  onPersistModels,
}: {
  label: string;
  prefix: string;
  settings: AppSettings;
  result: ModelListResult | null;
  loading: boolean;
  onRefresh: () => Promise<void>;
  onPersistModels: (models: string[], success?: string) => Promise<AppSettings | null>;
}) {
  const filterId = useId();
  const manualId = useId();
  const [query, setQuery] = useState("");
  const [enabledOnly, setEnabledOnly] = useState(false);
  const [manual, setManual] = useState("");
  const [busy, setBusy] = useState(false);
  const enabled = settings.models.map((m) => m.name);

  // The source's own order first (stable while toggling), then enabled models it didn't list.
  const all = useMemo(
    () => [
      ...new Set([
        ...(result?.models ?? []),
        ...enabled.filter((n) => n.startsWith(prefix)).map((n) => n.slice(prefix.length)),
      ]),
    ],
    [enabled, prefix, result],
  );
  const enabledHere = all.filter((n) => enabled.includes(`${prefix}${n}`)).length;
  const rows = all.filter(
    (n) =>
      n.toLowerCase().includes(query.trim().toLowerCase()) &&
      (!enabledOnly || enabled.includes(`${prefix}${n}`)),
  );

  const run = async (models: string[], success?: string) => {
    setBusy(true);
    await onPersistModels(models, success);
    setBusy(false);
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h5 className="font-display text-[15px] font-semibold text-starlight">
          Models{" "}
          <span className="font-sans text-sm font-normal text-dust tabular-nums">
            {enabledHere} of {all.length} enabled
          </span>
        </h5>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button variant="ghost" size="sm" onClick={() => void onRefresh()} disabled={loading}>
              <RefreshCw className={loading ? "animate-spin motion-reduce:animate-none" : ""} aria-hidden />
              Refresh
            </Button>
          </TooltipTrigger>
          <TooltipContent>Ask {label} which models are available</TooltipContent>
        </Tooltip>
      </div>
      <p className="text-sm text-dust" role="status">
        {loading ? `Asking ${label} which models you can use…` : result?.message}
      </p>

      {all.length > 5 && (
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative min-w-[12rem] flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-dust" aria-hidden />
            <label htmlFor={filterId} className="sr-only">
              Filter {label} models
            </label>
            <Input
              id={filterId}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter models"
              className="h-9 pl-9"
            />
          </div>
          <label className="flex items-center gap-2 text-sm text-dust">
            <Switch checked={enabledOnly} onCheckedChange={setEnabledOnly} />
            Enabled only
          </label>
        </div>
      )}

      {rows.length === 0 ? (
        <p className="rounded-xl border border-dashed border-white/10 px-4 py-6 text-center text-sm text-dust">
          {all.length === 0 ? "No models to show yet." : "No models match."}
        </p>
      ) : (
        <ul className="divide-y divide-white/[0.06] overflow-hidden rounded-xl border border-white/[0.08]">
          {rows.map((name) => {
            const full = `${prefix}${name}`;
            const on = enabled.includes(full);
            const isDefault = enabled[0] === full;
            const onlyOne = on && enabled.length === 1;
            const tools = result?.toolUse ? result.toolUse.has(name) : null;
            return (
              <li key={name} className="flex min-h-12 items-center gap-3 px-4 py-2">
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-mono text-sm text-starlight" title={name}>
                    {name}
                  </span>
                  {tools === true && (
                    <span className="mt-0.5 flex items-center gap-1 text-xs text-[#3DDC97]">
                      <Wrench className="size-3" aria-hidden />
                      Supports tool use
                    </span>
                  )}
                  {tools === false && (
                    <span className="mt-0.5 block text-xs text-dust">
                      Not marked for tool use: the agent may fail to look things up.
                    </span>
                  )}
                </span>
                {isDefault ? (
                  <Badge className="bg-cyan/15 text-cyan">Default</Badge>
                ) : (
                  on && (
                    <Button
                      variant="ghost"
                      size="xs"
                      disabled={busy}
                      onClick={() => run([full, ...enabled.filter((n) => n !== full)], `Default chat model: ${name}`)}
                      className="text-dust"
                    >
                      Make default
                    </Button>
                  )
                )}
                <Switch
                  checked={on}
                  disabled={busy || onlyOne}
                  title={onlyOne ? "Keep at least one model enabled" : undefined}
                  aria-label={`${on ? "Disable" : "Enable"} ${name}`}
                  onCheckedChange={(v) =>
                    run(v ? [...enabled, full] : enabled.filter((n) => n !== full), `${name} ${v ? "enabled" : "disabled"}`)
                  }
                />
              </li>
            );
          })}
        </ul>
      )}

      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          const name = manual.trim();
          if (!name) return;
          void run([...enabled, `${prefix}${name}`], `${name} added`).then(() => setManual(""));
        }}
      >
        <label className="sr-only" htmlFor={manualId}>
          Add a {label} model by name
        </label>
        <Input
          id={manualId}
          value={manual}
          onChange={(e) => setManual(e.target.value)}
          placeholder="Add a model by name"
          spellCheck={false}
          className="h-10 min-w-0 flex-1 font-mono placeholder:font-sans"
        />
        <Button type="submit" variant="outline" className="h-10" disabled={!manual.trim() || busy}>
          Add
        </Button>
      </form>
    </div>
  );
}
