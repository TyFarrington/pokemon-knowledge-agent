"use client";

import { X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { Evaluator } from "@/components/side-panel/evaluator";
import { ModelSettings } from "@/components/side-panel/model-settings";
import { Button } from "@/components/ui/button";

export const SIDE_PANEL_ID = "side-panel";

interface SidePanelState {
  open: boolean;
  setOpen: (open: boolean) => void;
  toggle: () => void;
  /** Bumped whenever enabled models or keys change, so the chat's model picker can refetch. */
  modelsVersion: number;
  modelsChanged: () => void;
}

const SidePanelContext = createContext<SidePanelState | null>(null);

export function useSidePanel() {
  const ctx = useContext(SidePanelContext);
  if (!ctx) throw new Error("useSidePanel must be used inside <SidePanelProvider>");
  return ctx;
}

export function SidePanelProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [modelsVersion, setModelsVersion] = useState(0);
  const value = useMemo<SidePanelState>(
    () => ({
      open,
      setOpen,
      toggle: () => setOpen((o) => !o),
      modelsVersion,
      modelsChanged: () => setModelsVersion((v) => v + 1),
    }),
    [open, modelsVersion],
  );
  return <SidePanelContext.Provider value={value}>{children}</SidePanelContext.Provider>;
}

/**
 * Right-hand panel for model providers and the evaluator. Pushes the page aside on wide screens
 * and overlays it on narrow ones. Mounted on first open and then only hidden, so a running
 * eval keeps going (and provider checks aren't repeated) while the panel is closed.
 */
export function SidePanel() {
  const { open, setOpen } = useSidePanel();
  const [mounted, setMounted] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const close = useCallback(() => setOpen(false), [setOpen]);
  if (open && !mounted) setMounted(true);

  useEffect(() => {
    if (!open) return;
    headingRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      // Let open popovers (selects, dialogs) handle their own Escape first.
      const popoverOpen = document.querySelector("[role=dialog][data-state=open], [role=listbox][data-state=open]");
      if (e.key === "Escape" && !e.defaultPrevented && !popoverOpen) close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, close]);

  if (!mounted && !open) return null;

  return (
    <aside
      id={SIDE_PANEL_ID}
      aria-labelledby="side-panel-title"
      hidden={!open}
      className="absolute inset-y-0 right-0 z-40 flex w-full flex-col border-l border-white/[0.06] bg-void/95 backdrop-blur-xl sm:w-[28rem] lg:static lg:z-auto lg:w-[30rem] lg:shrink-0 lg:bg-void/80"
    >
      <header className="flex items-center gap-3 border-b border-white/[0.06] px-5 py-3">
        <h2
          id="side-panel-title"
          ref={headingRef}
          tabIndex={-1}
          className="flex-1 font-display text-lg font-bold text-starlight focus:outline-none"
        >
          Models &amp; evals
        </h2>
        <Button variant="ghost" size="icon" onClick={close} aria-label="Close panel">
          <X />
        </Button>
      </header>
      <div className="relative min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-5">
        <ModelSettings />
        <Evaluator />
      </div>
    </aside>
  );
}
