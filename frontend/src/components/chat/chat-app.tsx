"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { AssistantMessage, UserMessage } from "@/components/chat/message";
import { useSidePanel } from "@/components/side-panel/side-panel";
import {
  deleteConversation,
  fetchConversation,
  fetchConversations,
  fetchEntities,
  fetchModels,
  streamChat,
  type AgentEvent,
  type AssistantState,
  type ConversationSummary,
  type EntityRef,
  type ModelsInfo,
  type StoredMessage,
} from "@/lib/chat";
import { NODE_META } from "@/lib/pokemon-style";

type Turn = { role: "user"; text: string } | { role: "assistant"; state: AssistantState };

const LEGACY_STORAGE_KEY = "pokedex-agent:conversations"; // pre-server history; cleared on load
const SUGGESTIONS = [
  "Which Pokémon counter Gengar, and why?",
  "What are the fastest Electric types?",
  "How does Eevee evolve into Sylveon?",
  "Which Pokémon have a stat spread like Snorlax?",
];

function toTurn(m: StoredMessage): Turn {
  if (m.role === "user") return { role: "user", text: m.content };
  return {
    role: "assistant",
    state: {
      text: m.content,
      tools: m.tools.map((t, i) => ({ id: String(i), name: t.name, status: t.ok ? "done" : "failed" })),
      entities: m.entities,
      error: m.error ?? undefined,
      done: true,
    },
  };
}

function applyEvent(s: AssistantState, event: AgentEvent): AssistantState {
  switch (event.type) {
    case "token":
      return { ...s, text: s.text + event.data.text };
    case "tool_call":
      return { ...s, tools: [...s.tools, { id: event.data.id, name: event.data.name, status: "running" }] };
    case "tool_result":
      return {
        ...s,
        tools: s.tools.map((t) =>
          t.id === event.data.id ? { ...t, status: event.data.ok ? "done" : "failed" } : t,
        ),
        entities: [...new Set([...s.entities, ...event.data.entities])],
      };
    case "done":
      return { ...s, done: true };
    case "error":
      return { ...s, error: event.data.message, done: true };
    case "conversation":
      return s;
  }
}

export function ChatApp() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const ask = searchParams.get("ask");
  // Free text from another tab, e.g. the Battle tab's "Ask the agent about this fight".
  const prefillText = searchParams.get("q")?.slice(0, 1000) ?? null;

  const [summaries, setSummaries] = useState<ConversationSummary[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const [entities, setEntities] = useState<Map<string, EntityRef>>(new Map());
  const [models, setModels] = useState<ModelsInfo | null>(null);
  const { setOpen: setPanelOpen, modelsVersion } = useSidePanel();
  const [model, setModel] = useState<string | undefined>(undefined);
  const [input, setInput] = useState<string | null>(null);
  const [streaming, setStreaming] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  // Bumped whenever the visible conversation changes, so a stale stream can't write into it.
  const viewRef = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const refreshSummaries = () =>
    fetchConversations()
      .then((list) => {
        setSummaries(list);
        setHistoryError(null);
      })
      .catch(() => setHistoryError("History is unavailable while the backend is offline."));

  useEffect(() => {
    const controller = new AbortController();
    fetchEntities(controller.signal)
      .then((list) => setEntities(new Map(list.map((e) => [e.id, e]))))
      .catch(() => undefined); // chips are optional; chat still works without them
    fetchConversations(controller.signal)
      .then(setSummaries)
      .catch((e: Error) => {
        if (e.name !== "AbortError") setHistoryError("History is unavailable while the backend is offline.");
      });
    try {
      window.localStorage.removeItem(LEGACY_STORAGE_KEY);
    } catch {
      // Storage blocked: nothing to clean up.
    }
    return () => controller.abort();
  }, []);

  // Refetch whenever the side panel changes enabled models or keys.
  useEffect(() => {
    const controller = new AbortController();
    fetchModels(controller.signal)
      .then(setModels)
      .catch(() => undefined);
    return () => controller.abort();
  }, [modelsVersion]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns]);

  // Arriving from the graph's "Ask about X" link pre-fills (not sends) a question about X.
  // Pre-filled, never auto-sent: sending is what calls the model.
  const askPrefill = useMemo(() => {
    if (prefillText) return prefillText;
    if (!ask) return null;
    const entity = entities.get(ask);
    if (!entity) return null;
    return entity.kind === "pokemon"
      ? `Tell me about ${entity.label}.`
      : `What should I know about the ${NODE_META[entity.kind].label.toLowerCase()} ${entity.label}?`;
  }, [ask, entities, prefillText]);
  const value = input ?? askPrefill ?? "";

  const switchView = (id: string | null) => {
    abortRef.current?.abort(); // the server still saves whatever was answered so far
    viewRef.current += 1;
    setActiveId(id);
    setPendingDelete(null);
  };

  async function openConversation(id: string) {
    if (id === activeId) return;
    switchView(id);
    const view = viewRef.current;
    setTurns([]);
    try {
      const detail = await fetchConversation(id);
      if (viewRef.current === view) setTurns(detail.messages.map(toTurn));
    } catch {
      if (viewRef.current === view) {
        setTurns([{ role: "assistant", state: { text: "", tools: [], entities: [], done: true, error: "This conversation couldn't be loaded." } }]);
      }
    }
  }

  const newChat = () => {
    switchView(null);
    setTurns([]);
    setInput("");
    inputRef.current?.focus();
  };

  async function removeConversation(id: string) {
    if (pendingDelete !== id) {
      setPendingDelete(id);
      return;
    }
    await deleteConversation(id).catch(() => undefined);
    setSummaries((list) => list.filter((c) => c.id !== id));
    setPendingDelete(null);
    if (id === activeId) newChat();
  }

  const selectedModel = model ?? models?.default;
  const selectedStatus = models?.models.find((m) => m.name === selectedModel);
  // Known not to work yet (missing key): explain up front instead of failing after sending.
  const notReady = selectedStatus && !selectedStatus.ready ? selectedStatus : null;

  async function send(text: string) {
    const question = text.trim();
    if (!question || streaming || notReady) return;
    if (ask || prefillText) router.replace("/", { scroll: false });

    const view = viewRef.current;
    const updateAssistant = (update: (s: AssistantState) => AssistantState) => {
      if (viewRef.current !== view) return;
      setTurns((ts) => {
        const last = ts[ts.length - 1];
        return last?.role === "assistant" ? [...ts.slice(0, -1), { ...last, state: update(last.state) }] : ts;
      });
    };

    setTurns((ts) => [
      ...ts,
      { role: "user", text: question },
      { role: "assistant", state: { text: "", tools: [], entities: [], done: false } },
    ]);
    setInput("");
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await streamChat(
        question,
        activeId,
        selectedModel,
        (event) => {
          if (event.type === "conversation" && viewRef.current === view) {
            setActiveId(event.data.id);
            setSummaries((list) => [
              { id: event.data.id, title: event.data.title, updated_at: new Date().toISOString(), message_count: 1 },
              ...list.filter((c) => c.id !== event.data.id),
            ]);
          }
          updateAssistant((s) => applyEvent(s, event));
        },
        controller.signal,
      );
      updateAssistant((s) => (s.done ? s : { ...s, done: true }));
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === "AbortError";
      updateAssistant((s) => ({
        ...s,
        done: true,
        error: aborted
          ? s.text ? undefined : "Stopped."
          : "Couldn't reach the backend. Start it with `uv run uvicorn app.main:app` in backend/.",
      }));
    } finally {
      setStreaming(false);
      abortRef.current = null;
      refreshSummaries();
      inputRef.current?.focus();
    }
  }

  return (
    <main className="starfield flex min-h-0 flex-1">
      <aside className="hidden w-64 shrink-0 flex-col border-r border-white/[0.06] p-3 md:flex" aria-label="Conversations">
        <button
          onClick={newChat}
          className="glass mb-3 rounded-xl px-3 py-2.5 text-left font-display text-[15px] font-semibold text-starlight transition hover:border-cyan/40"
        >
          New chat
        </button>
        <h2 className="px-2 pb-1 font-display text-sm font-semibold text-dust">History on this computer</h2>
        <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto">
          {historyError && <li className="px-2 py-1 text-sm text-dust">{historyError}</li>}
          {!historyError && summaries.length === 0 && (
            <li className="px-2 py-1 text-sm text-dust">Your conversations will show up here.</li>
          )}
          {summaries.map((c) => (
            <li key={c.id} className="group flex items-center gap-1">
              <button
                onClick={() => openConversation(c.id)}
                aria-current={c.id === activeId ? "true" : undefined}
                className={`min-w-0 flex-1 truncate rounded-lg px-2 py-2 text-left text-sm transition ${
                  c.id === activeId ? "bg-white/[0.08] text-starlight" : "text-dust hover:bg-white/[0.04] hover:text-starlight"
                }`}
              >
                {c.title}
              </button>
              <button
                onClick={() => removeConversation(c.id)}
                onBlur={() => setPendingDelete((p) => (p === c.id ? null : p))}
                aria-label={pendingDelete === c.id ? `Confirm deleting "${c.title}"` : `Delete "${c.title}"`}
                className={`shrink-0 rounded-md px-2 py-1.5 text-xs transition ${
                  pendingDelete === c.id
                    ? "bg-[#FF4D6D]/20 text-[#FF8FA3]"
                    : "text-dust opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 hover:text-starlight focus-visible:opacity-100"
                }`}
              >
                {pendingDelete === c.id ? "Delete?" : "✕"}
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto" aria-live="polite">
          {turns.length === 0 ? (
            <EmptyState onPick={(q) => send(q)} />
          ) : (
            <div className="mx-auto max-w-[46rem] space-y-7 px-4 py-8">
              {turns.map((t, i) =>
                t.role === "user" ? (
                  <UserMessage key={i} text={t.text} />
                ) : (
                  <AssistantMessage key={i} state={t.state} entities={entities} />
                ),
              )}
            </div>
          )}
        </div>

        {notReady && (
          <div
            role="status"
            className="mx-auto mb-3 w-[calc(100%-2rem)] max-w-[44rem] rounded-xl border border-[#FFD95A]/40 bg-[#FFD95A]/[0.07] px-4 py-3 text-sm text-starlight"
          >
            <p className="font-display font-semibold">Chat needs an API key for {notReady.name}</p>
            <p className="mt-1 text-dust">
              Add it in{" "}
              <button type="button" onClick={() => setPanelOpen(true)} className="text-cyan underline">
                Models &amp; evals
              </button>
              ; it&apos;s stored in this computer&apos;s credential store, not in the browser. The knowledge
              graph and semantic search work without it.
            </p>
          </div>
        )}

        <form
          className="mx-auto w-full max-w-[46rem] px-4 pb-5"
          onSubmit={(e) => {
            e.preventDefault();
            send(value);
          }}
        >
          <div className="glass flex items-end gap-2 rounded-[20px] p-2 pl-4 focus-within:border-cyan/60 focus-within:shadow-[0_0_0_1px_var(--color-cyan)]">
            <label htmlFor="chat-input" className="sr-only">
              Ask about any Gen 1 Pokémon
            </label>
            <textarea
              id="chat-input"
              ref={inputRef}
              value={value}
              rows={1}
              onChange={(e) => {
                setInput(e.target.value);
                e.target.style.height = "auto";
                e.target.style.height = `${Math.min(e.target.scrollHeight, 200)}px`;
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  send(value);
                }
              }}
              placeholder="Ask about any Gen 1 Pokémon…"
              className="max-h-[200px] min-h-[2.75rem] flex-1 resize-none bg-transparent py-2.5 text-[15px] text-starlight placeholder:text-dust focus:outline-none focus-visible:outline-none"
            />
            {streaming ? (
              <button
                type="button"
                onClick={() => abortRef.current?.abort()}
                className="min-h-11 rounded-xl border border-white/15 px-4 font-display font-semibold text-starlight hover:bg-white/5"
              >
                Stop
              </button>
            ) : (
              <button
                type="submit"
                disabled={!value.trim() || Boolean(notReady)}
                className="min-h-11 rounded-xl bg-cyan/90 px-4 font-display font-semibold text-void transition hover:bg-cyan disabled:cursor-not-allowed disabled:opacity-40"
              >
                Send
              </button>
            )}
          </div>
          <div className="mt-2 flex items-center justify-between gap-3 px-1 text-xs text-dust">
            <span>Answers are checked against the Pokédex database. Enter to send, Shift+Enter for a new line.</span>
            {models && models.models.length > 1 ? (
              <label className="flex items-center gap-1.5">
                <span className="sr-only">Model</span>
                <select
                  value={selectedModel}
                  onChange={(e) => setModel(e.target.value)}
                  className="rounded-md border border-white/10 bg-void px-2 py-1 text-xs text-starlight"
                >
                  {models.models.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.ready ? m.name : `${m.name} (needs key)`}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              models && <span className="truncate">{models.default}</span>
            )}
          </div>
        </form>
      </section>
    </main>
  );
}

function EmptyState({ onPick }: { onPick: (q: string) => void }) {
  return (
    <div className="mx-auto flex h-full max-w-[46rem] flex-col justify-center px-4 py-10">
      <h1 className="font-display text-[34px] leading-tight font-bold text-starlight">Ask the Pokédex</h1>
      <p className="mt-2 max-w-prose text-[15px] text-dust">
        Matchups, counters, evolutions, moves and stats for all of Gen 1 and their evolution
        families. Every answer is looked up, not remembered.
      </p>
      <ul className="mt-6 space-y-2">
        {SUGGESTIONS.map((q) => (
          <li key={q}>
            <button
              onClick={() => onPick(q)}
              className="w-full rounded-xl border border-white/[0.08] bg-white/[0.02] px-4 py-3 text-left text-[15px] text-starlight transition hover:border-cyan/40 hover:bg-white/[0.05]"
            >
              {q}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
