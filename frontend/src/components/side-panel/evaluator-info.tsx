"use client";

import { Info } from "lucide-react";
import { useRef, useState } from "react";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";

/**
 * A small info button that explains something. Opens on click, tap or Enter/Space (so keyboard
 * and touch users get it too), and on hover for mouse users; closes on Escape or outside click.
 */
export function InfoTip({
  label,
  children,
  side = "top",
  align = "center",
  className = "",
}: {
  label: string; // accessible name: "About grounding rate"
  children: React.ReactNode;
  side?: "top" | "bottom" | "left" | "right";
  align?: "start" | "center" | "end"; // "end" for buttons at the panel's right edge
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hover = (next: boolean) => (e: React.PointerEvent) => {
    if (e.pointerType !== "mouse") return; // touch opens on tap only
    if (hoverTimer.current) clearTimeout(hoverTimer.current);
    hoverTimer.current = setTimeout(() => setOpen(next), next ? 150 : 200);
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={label}
          onPointerEnter={hover(true)}
          onPointerLeave={hover(false)}
          className={`-m-1 grid size-6 shrink-0 place-items-center rounded-full text-dust/55 transition hover:text-starlight focus-visible:text-starlight focus-visible:outline-2 focus-visible:outline-cyan aria-expanded:text-starlight ${className}`}
        >
          <Info className="size-3.5" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent
        side={side}
        align={align}
        collisionPadding={12}
        onPointerEnter={hover(true)}
        onPointerLeave={hover(false)}
        className="w-[min(20rem,calc(100vw-2rem))] space-y-2 text-xs leading-relaxed"
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}

/** A definition laid out the same way everywhere: what, formula, reading, caveats. */
export function MetricDoc({
  title,
  what,
  formula,
  terms,
  reading,
  caveat,
}: {
  title: string;
  what: React.ReactNode;
  formula?: string;
  terms?: [string, string][];
  reading?: React.ReactNode;
  caveat?: React.ReactNode;
}) {
  return (
    <>
      <p className="text-[0.8125rem] font-semibold text-starlight">{title}</p>
      <p className="text-dust">{what}</p>
      {formula && (
        <p className="rounded-md bg-white/[0.05] px-2 py-1.5 font-mono text-[0.75rem] text-starlight">{formula}</p>
      )}
      {terms && (
        <dl className="grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5">
          {terms.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="font-mono text-starlight">{k}</dt>
              <dd className="text-dust">{v}</dd>
            </div>
          ))}
        </dl>
      )}
      {reading && <p className="text-dust">{reading}</p>}
      {caveat && <p className="border-l-2 border-[#f0c45a]/60 pl-2 text-dust">{caveat}</p>}
    </>
  );
}

// --- Definitions (from the accepted metric dictionary) -----------------------------------------

export const DOCS = {
  cai: (
    <MetricDoc
      title="Composite Accuracy Index (CAI-v1)"
      what="One 0–100 score for how accurate the answers were. Claims the evaluator couldn't check count against it, so it only gets high when most of an answer was checked and right. It isn't a probability that an answer is correct."
      formula="CAI = 100 × (S/N) × [0.70 + 0.20·(G/N) + 0.10·(R/N)]"
      terms={[
        ["S", "claims canonically supported"],
        ["G", "claims supported by evidence retrieved in the same turn"],
        ["R", "claims conclusively resolved (supported or contradicted)"],
        ["N", "all extracted factual claims"],
      ]}
      reading="Higher is better. Unresolved claims count in N but not in S, so they pull the index down: an answer only scores well when most of what it says was checked and supported."
      caveat="N/A when a response isn't eligible (no factual claims, incomplete trace, or ungradable grounding). The cohort score sums integer counts across responses, then applies the formula once."
    />
  ),
  exact_correctness: (
    <MetricDoc
      title="Deterministic factual correctness"
      what="Of the claims the evaluator could check against the Pokédex database, how many were right."
      formula="D_S / (D_S + D_C)"
      terms={[
        ["D_S", "deterministically supported"],
        ["D_C", "deterministically contradicted"],
      ]}
      reading="Higher is better."
      caveat="Not the share of all claims that are correct. 3 of 3 resolved claims is 100% even if the answer made 39 claims; read it together with verification coverage."
    />
  ),
  grounding_rate: (
    <MetricDoc
      title="Grounding rate"
      what="How many of the answer's claims came from what the tools returned in that chat, rather than from the model's memory."
      formula="G / N"
      reading="Higher is better: the answer relied on what it looked up rather than on the model's memory."
      caveat="Grounding doesn't prove truth on its own, and a canonically correct claim can still be ungrounded."
    />
  ),
  contradiction_rate: (
    <MetricDoc
      title="Canonical contradiction rate"
      what="How many of the answer's claims the database says are wrong."
      formula="(D_C + M_C) / N"
      terms={[
        ["D_C", "deterministically contradicted"],
        ["M_C", "contradicted by the semantic layer (0 until it exists)"],
      ]}
      reading="Lower is better."
      caveat="0% doesn't mean an answer is error-free: when verification coverage is low, most claims were never checked."
    />
  ),
  verification_coverage: (
    <MetricDoc
      title="Verification coverage"
      what="How many of the answer's claims the evaluator could check at all (found right or wrong). The other percentages only describe this part."
      formula="R / N"
      reading="Higher is better: more of the answer has actually been checked."
      caveat="Low coverage means the other percentages describe only a small part of the answer."
    />
  ),
  exact_contradiction_rate: (
    <MetricDoc
      title="Deterministic contradiction rate"
      what="Claims the deterministic checker found contradicted by reference.db, as a share of all extracted claims."
      formula="D_C / N"
      reading="Lower is better."
      caveat="Only the deterministic layer's verdicts; 0% with low coverage means little was checked."
    />
  ),
  exact_coverage: (
    <MetricDoc
      title="Deterministic coverage"
      what="Claims the deterministic checker resolved (supported or contradicted), as a share of all extracted claims."
      formula="(D_S + D_C) / N"
      reading="Higher is better."
      caveat="Free-form claims the exact rules can't parse stay unknown here; that gap is what the semantic layer is for."
    />
  ),
} as const;

export const LOW_COVERAGE = 0.5;

export const LOW_COVERAGE_DOC = (
  <MetricDoc
    title="Low verification coverage"
    what="Fewer than half of the extracted claims could be checked, so the correctness and contradiction figures describe only the checked part of the answers."
    reading="Treat 100% correctness here as “every checked claim was right”, not “the answer was right”. CAI-v1 already reflects this: unresolved claims lower it."
  />
);

export type LayerId = "combined" | "deterministic" | "semantic" | "retrieval";

export const LAYERS: Record<
  LayerId,
  { label: string; available: boolean; doc: React.ReactNode }
> = {
  combined: {
    label: "Combined",
    available: true,
    doc: (
      <MetricDoc
        title="Combined overview"
        what="Answer-level accuracy: CAI-v1 and its supporting KPIs, from deterministic verdicts plus semantic verdicts once that layer exists and has been independently validated."
        reading="Today only the deterministic layer runs, so combined and deterministic resolve the same claims."
        caveat="Retrieval-quality metrics are never blended into CAI-v1."
      />
    ),
  },
  deterministic: {
    label: "Deterministic",
    available: true,
    doc: (
      <MetricDoc
        title="Deterministic verification"
        what="Checks structured claims (types, stats, abilities, evolutions, moves…) independently against the canonical reference.db, and checks whether each claim was grounded in the turn's tool results."
        reading="Produces exact supported / contradicted / unknown verdicts, deterministic correctness, contradiction rate and coverage."
        caveat="Free-form statements no rule can parse stay unknown; it never guesses."
      />
    ),
  },
  semantic: {
    label: "Semantic",
    available: false,
    doc: (
      <MetricDoc
        title="Semantic verification"
        what="An optional local NLI model for claims the deterministic checker leaves unresolved: entailment, contradiction, neutral/unknown or abstain."
        reading="Will show only its additional contribution (claims newly resolved beyond the deterministic layer) and its own validation diagnostics. It never overrides a deterministic verdict, and must be calibrated and validated before it counts toward CAI-v1."
        caveat="Not implemented yet: unavailable until it's built, installed and enabled. Nothing here is estimated."
      />
    ),
  },
  retrieval: {
    label: "Retrieval",
    available: false,
    doc: (
      <MetricDoc
        title="Retrieval quality"
        what="How well each tool retrieved the evidence a question needed: structured field accuracy, semantic search Precision@k / Recall@k / MRR, graph edge correctness, battle validation and routing diagnostics, where labelled."
        reading="Measures the tools, not whether the answer was true, with its own denominators. Kept separate from CAI-v1."
        caveat="Not implemented yet. Nothing here is estimated."
      />
    ),
  },
};
