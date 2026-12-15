"use client";

import { SlidersHorizontal } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { SIDE_PANEL_ID, useSidePanel } from "@/components/side-panel/side-panel";

const TABS = [
  { href: "/", label: "Chat", short: "Chat" },
  { href: "/graph", label: "Knowledge graph", short: "Graph" },
  { href: "/pokedex", label: "Pokédex", short: "Pokédex" },
  { href: "/battle", label: "Battle", short: "Battle" },
];

/** The app mark: a Poké Ball drawn here (no image file), with the old cyan dot's glow. */
function PokeBall() {
  return (
    <svg
      aria-hidden
      viewBox="0 0 24 24"
      className="h-6 w-6 shrink-0 drop-shadow-[0_0_6px_rgba(255,77,109,0.55)]"
    >
      <circle cx="12" cy="12" r="11" fill="#F4F6FF" />
      <path d="M1 12a11 11 0 0 1 22 0Z" fill="#FF4D6D" />
      <circle cx="12" cy="12" r="11" fill="none" stroke="#070A1A" strokeWidth="1.5" />
      <path d="M1 12h22" stroke="#070A1A" strokeWidth="1.5" />
      <circle cx="12" cy="12" r="3.6" fill="#F4F6FF" stroke="#070A1A" strokeWidth="1.5" />
      <circle cx="12" cy="12" r="1.4" fill="#F4F6FF" stroke="#070A1A" strokeWidth="0.8" />
    </svg>
  );
}

export function Nav() {
  const pathname = usePathname();
  const panel = useSidePanel();
  return (
    <header data-titlebar className="relative z-30 flex h-14 shrink-0 items-center gap-3 border-b border-white/[0.06] bg-void px-4 sm:gap-6 md:px-5">
      <Link href="/" className="flex items-center gap-2.5">
        <PokeBall />
        <span className="hidden font-display text-[17px] font-bold text-starlight sm:inline">Pokémon Knowledge Agent</span>
        <span className="sr-only sm:hidden">Pokémon Knowledge Agent</span>
      </Link>
      <nav className="flex gap-1" aria-label="Main">
        {TABS.map((tab) => {
          const active = tab.href === "/" ? pathname === "/" : pathname.startsWith(tab.href);
          return (
            <Link
              key={tab.href}
              href={tab.href}
              aria-current={active ? "page" : undefined}
              className={`relative rounded-lg px-3 py-1.5 text-[15px] transition-colors ${
                active ? "text-starlight" : "text-dust hover:text-starlight"
              }`}
            >
              <span className="hidden sm:inline">{tab.label}</span>
              <span className="sm:hidden">{tab.short}</span>
              {active && (
                <span
                  aria-hidden
                  className="absolute inset-x-3 -bottom-[11px] h-0.5 rounded-full bg-cyan shadow-[0_0_10px_var(--color-cyan)]"
                />
              )}
            </Link>
          );
        })}
      </nav>
      <button
        type="button"
        onClick={panel.toggle}
        aria-expanded={panel.open}
        aria-controls={SIDE_PANEL_ID}
        className={`ml-auto flex items-center gap-2 rounded-lg px-3 py-1.5 text-[15px] transition-colors ${
          panel.open ? "bg-white/[0.08] text-starlight" : "text-dust hover:text-starlight"
        }`}
      >
        <SlidersHorizontal className="size-4" aria-hidden />
        <span className="hidden sm:inline">Models &amp; evals</span>
        <span className="sr-only sm:hidden">Models and evals</span>
      </button>
    </header>
  );
}
