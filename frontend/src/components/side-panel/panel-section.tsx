"use client";

import { ChevronDown } from "lucide-react";
import { useState } from "react";

/**
 * A collapsible card in the Models & evals panel. A native <details>: closed sections stay
 * mounted, so a running eval keeps going and provider checks aren't repeated. Which sections are
 * open is remembered in this browser.
 */
export function PanelSection({
  id,
  icon,
  title,
  summary,
  defaultOpen = false,
  children,
}: {
  id: string;
  icon: React.ReactNode;
  title: string;
  /** Short status shown in the header, visible while collapsed. */
  summary?: React.ReactNode;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const storageKey = `side-panel:${id}`;
  const [open, setOpen] = useState(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      return saved === null ? defaultOpen : saved === "1";
    } catch {
      return defaultOpen; // storage blocked: fall back to the default
    }
  });

  return (
    <details
      id={`panel-${id}`}
      open={open}
      onToggle={(e) => {
        const next = e.currentTarget.open;
        // A <details> rendered open fires "toggle" on mount too: only remember real clicks.
        if (next === open) return;
        setOpen(next);
        try {
          localStorage.setItem(storageKey, next ? "1" : "0");
        } catch {
          // not remembered this time; harmless
        }
      }}
      className="group glass overflow-hidden rounded-[22px]"
    >
      <summary
        className="flex cursor-pointer list-none items-center gap-3 rounded-[22px] px-4 py-3.5 transition select-none hover:bg-white/[0.04] focus-visible:outline-2 focus-visible:outline-cyan [&::-webkit-details-marker]:hidden"
      >
        <span className="grid size-9 shrink-0 place-items-center rounded-full bg-white/[0.06] text-cyan">{icon}</span>
        <span className="min-w-0 flex-1">
          <span className="block font-display text-base font-bold text-starlight">{title}</span>
          {summary && <span className="block truncate text-xs text-dust">{summary}</span>}
        </span>
        <ChevronDown className="size-5 shrink-0 text-dust transition-transform group-open:rotate-180" aria-hidden />
      </summary>
      <div className="space-y-4 border-t border-white/[0.06] px-4 pt-4 pb-5">{children}</div>
    </details>
  );
}
