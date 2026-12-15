"use client";

import { X } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { fetchInspection, type ClaimDetail, type Inspection } from "@/lib/evaluator";

const VERDICT: Record<string, { label: string; color: string }> = {
  supported: { label: "Supported", color: "#3DDC97" },
  contradicted: { label: "Contradicted", color: "#FF6B81" },
  unknown: { label: "Unknown", color: "#8a90b8" },
  abstained: { label: "Abstained", color: "#8a90b8" },
};

const MESSAGE_NOTE: Record<Inspection["message"], string | null> = {
  available: null,
  changed:
    "The message was edited after it was evaluated (its fingerprint no longer matches), so claim text isn't shown. Verdicts still refer to the original positions.",
  missing: "The original message is gone, so claim text can't be shown. Verdicts and positions are kept.",
  not_applicable: "This result has no stored message to read claims from.",
};

const words = (s: string) => s.replaceAll("_", " ");

/**
 * One response's claim verdicts. Claim text is cut from the original assistant message at the
 * stored positions, only when the message's fingerprint still matches; nothing is reconstructed.
 */
export function ClaimInspector({ id, onClose }: { id: string; onClose: () => void }) {
  const [data, setData] = useState<{ id: string; detail: Inspection } | null>(null);
  const [error, setError] = useState<{ id: string; message: string } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchInspection(id, controller.signal)
      .then((detail) => setData({ id, detail }))
      .catch((e: Error) => e.name !== "AbortError" && setError({ id, message: e.message }));
    return () => controller.abort();
  }, [id]);

  const detail = data?.id === id ? data.detail : null;
  const failure = error?.id === id ? error.message : null;

  return (
    <section aria-label="Claim inspector" className="space-y-3 rounded-[18px] border border-cyan/20 bg-cyan/[0.025] px-4 py-3">
      <header className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold text-starlight">Claims in this response</h3>
          {detail && (
            <p className="text-xs text-dust">
              {new Date(detail.result.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })} · {detail.result.model}
              {detail.result.golden_case_id && <> · case <span className="font-mono">{detail.result.golden_case_id}</span></>}
            </p>
          )}
        </div>
        <Button variant="ghost" size="icon" className="size-8" onClick={onClose} aria-label="Close claim inspector">
          <X aria-hidden />
        </Button>
      </header>

      {failure && <p role="alert" className="text-sm text-[#FF6B81]">{failure}</p>}
      {!detail && !failure && <p className="text-sm text-dust" role="status">Loading claims…</p>}

      {detail && (
        <>
          {MESSAGE_NOTE[detail.message] && (
            <p className="rounded-xl border border-[#FFD95A]/30 bg-[#FFD95A]/[0.06] px-3 py-2 text-xs text-starlight">
              {MESSAGE_NOTE[detail.message]}
            </p>
          )}
          {detail.result.counts === null ? (
            <p className="text-sm text-dust">
              Not evaluated ({words(detail.result.status)}
              {detail.result.status_reason ? `: ${words(detail.result.status_reason)}` : ""}). There are no claims to show.
            </p>
          ) : detail.claims.length === 0 ? (
            <p className="text-sm text-dust">No factual claims were found in this response.</p>
          ) : (
            <>
            <p className="text-xs text-dust">
              Raw tool results aren&rsquo;t kept after scoring. Each claim keeps its verdict and the tool calls it was checked against.
            </p>
            <ol className="divide-y divide-white/[0.06]">
              {detail.claims.map((c, i) => (
                <ClaimRow key={`${c.claim_key}:${i}`} claim={c} />
              ))}
            </ol>
            </>
          )}
        </>
      )}
    </section>
  );
}

function ClaimRow({ claim }: { claim: ClaimDetail }) {
  const v = VERDICT[claim.status] ?? { label: words(claim.status), color: "#8a90b8" };
  return (
    <li className="space-y-1.5 py-3 first:pt-1 last:pb-0">
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <span
          className="rounded-full px-2 py-0.5 font-semibold"
          style={{ color: v.color, background: `color-mix(in oklab, ${v.color} 14%, transparent)` }}
        >
          {v.label}
        </span>
        <span className="rounded-full bg-white/[0.06] px-2 py-0.5 text-dust">
          {claim.grounding === "grounded" ? "Grounded in tool results" : words(claim.grounding)}
        </span>
        <span className="text-dust">{words(claim.kind)}</span>
      </div>
      {claim.text ? (
        <blockquote className="border-l-2 border-white/15 pl-2.5 text-[0.8125rem] leading-relaxed text-starlight">{claim.text[0]}</blockquote>
      ) : (
        <p className="text-xs text-dust italic">Text unavailable</p>
      )}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
        <dt className="text-dust">Why</dt>
        <dd className="text-starlight">
          {words(claim.reason)} · {words(claim.method)}
        </dd>
        {claim.grounding_reason && (
          <>
            <dt className="text-dust">Grounding</dt>
            <dd className="text-starlight">{words(claim.grounding_reason)}</dd>
          </>
        )}
        <dt className="text-dust">Position</dt>
        <dd className="font-mono text-starlight">{claim.spans.map(([s, e]) => `${s}–${e}`).join(", ")}</dd>
        {claim.source_refs.length > 0 && (
          <>
            <dt className="text-dust">Checked in</dt>
            <dd className="font-mono break-words text-starlight">{claim.source_refs.join(", ")}</dd>
          </>
        )}
        {claim.evidence_refs.length > 0 && (
          <>
            <dt className="text-dust">Tool calls</dt>
            <dd className="font-mono break-words text-starlight">{claim.evidence_refs.map((r) => `${r.tool} (${r.tool_call_id})`).join(", ")}</dd>
          </>
        )}
        <dt className="text-dust">Claim key</dt>
        <dd className="font-mono break-all text-dust">{claim.claim_key}</dd>
      </dl>
    </li>
  );
}
