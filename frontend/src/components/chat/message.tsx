"use client";

import Link from "next/link";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { EntityGlyph } from "@/components/graph/entity-glyph";
import type { GraphNode } from "@/lib/api";
import { TOOL_LABELS, type AssistantState, type EntityRef } from "@/lib/chat";

// In-app links ("Watch this fight" -> /battle?…) navigate client-side, keeping the chat state;
// anything else opens in a new tab. react-markdown already drops unsafe URLs (javascript: …).
const MARKDOWN_COMPONENTS: Components = {
  a: ({ href, children }) =>
    href?.startsWith("/") && !href.startsWith("//") ? (
      <Link href={href}>{children}</Link>
    ) : (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ),
};

export function UserMessage({ text }: { text: string }) {
  return (
    <div className="flex justify-end">
      <p className="glass max-w-[85%] rounded-[18px] rounded-br-md px-4 py-2.5 text-[15px] whitespace-pre-wrap text-starlight">
        {text}
      </p>
    </div>
  );
}

export function AssistantMessage({
  state,
  entities,
}: {
  state: AssistantState;
  entities: Map<string, EntityRef>;
}) {
  const running = state.tools.find((t) => t.status === "running");
  const thinking = !state.done && !state.text && !running && !state.error;
  const chips = state.entities
    .map((id) => entities.get(id))
    .filter((e): e is EntityRef => Boolean(e))
    .slice(0, 10);

  return (
    <div className="flex gap-3">
      <span
        aria-hidden
        className="mt-1.5 h-3 w-3 shrink-0 rounded-full bg-cyan shadow-[0_0_12px_2px_var(--color-cyan)]"
      />
      <div className="min-w-0 flex-1 space-y-3">
        {(running || thinking) && (
          <p className="flex items-center gap-2 text-sm text-dust" role="status">
            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-cyan motion-reduce:animate-none" />
            {running ? `${TOOL_LABELS[running.name] ?? "Looking things up"}…` : "Thinking…"}
          </p>
        )}

        {state.text && (
          <div className="prose-holo max-w-none text-[15px] leading-relaxed text-starlight">
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={MARKDOWN_COMPONENTS}>
              {state.text}
            </ReactMarkdown>
          </div>
        )}

        {state.error && (
          <p className="rounded-xl border border-[#FF4D6D]/40 bg-[#FF4D6D]/10 px-4 py-3 text-sm text-starlight">
            {state.error}
          </p>
        )}

        {state.done && chips.length > 0 && (
          <div className="flex flex-wrap gap-1.5" aria-label="Open in the knowledge graph">
            {chips.map((e) => (
              <Link
                key={e.id}
                href={`/graph?focus=${encodeURIComponent(e.id)}`}
                className="inline-flex min-h-8 items-center gap-2 rounded-full border border-white/10 bg-white/[0.04] py-1 pr-3 pl-1 text-sm text-starlight transition hover:border-cyan/50 hover:bg-white/[0.08]"
                title={`Open ${e.label} in the knowledge graph`}
              >
                <EntityGlyph node={toNode(e)} size={24} />
                {e.label}
              </Link>
            ))}
          </div>
        )}

        {state.done && state.tools.length > 0 && (
          <p className="text-xs text-dust">
            Checked against the Pokédex with {state.tools.length}{" "}
            {state.tools.length === 1 ? "lookup" : "lookups"}
            {state.tools.some((t) => t.status === "failed") ? ", some found nothing" : ""}.
          </p>
        )}
      </div>
    </div>
  );
}

function toNode(e: EntityRef): GraphNode {
  return {
    id: e.id,
    label: e.label,
    kind: e.kind,
    data: { dex_id: e.dex_id ?? undefined, types: e.types, type: e.move_type ?? undefined },
  };
}
