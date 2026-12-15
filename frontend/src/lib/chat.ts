import { API_URL, type NodeKind } from "@/lib/api";

export interface ToolActivity {
  id: string;
  name: string;
  status: "running" | "done" | "failed";
}

export interface AssistantState {
  text: string;
  tools: ToolActivity[];
  entities: string[];
  error?: string;
  done: boolean;
}

export interface EntityRef {
  id: string;
  label: string;
  kind: NodeKind;
  dex_id: number | null;
  types: string[];
  move_type: string | null;
}

export type AgentEvent =
  | { type: "conversation"; data: { id: string; title: string } }
  | { type: "token"; data: { text: string } }
  | { type: "tool_call"; data: { id: string; name: string; arguments: string } }
  | { type: "tool_result"; data: { id: string; name: string; ok: boolean; entities: string[] } }
  | { type: "done"; data: { model?: string } }
  | { type: "error"; data: { message: string } };

/** Plain-language status for each tool, so the UI never shows raw function names. */
export const TOOL_LABELS: Record<string, string> = {
  get_pokemon: "Reading the Pokédex entry",
  search_pokemon: "Searching Pokémon",
  semantic_search: "Finding related Pokémon",
  get_entity: "Looking up details",
  type_effectiveness: "Checking the type chart",
  get_counters: "Finding counters",
  compare_matchup: "Comparing the matchup",
  simulate_battle: "Simulating the battle",
  get_similar_stats: "Comparing stat spreads",
  get_evolution_chain: "Tracing the evolution family",
  stat_summary: "Crunching stats",
  count_by_type: "Counting by type",
  graph_neighborhood: "Exploring connections",
};

export interface ModelStatus {
  name: string;
  ready: boolean;
  missing_keys: string[];
}

export interface ModelsInfo {
  models: ModelStatus[];
  default: string;
}

export async function fetchModels(signal?: AbortSignal) {
  const res = await fetch(`${API_URL}/chat/models`, { signal });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (await res.json()) as ModelsInfo;
}

export async function fetchEntities(signal?: AbortSignal) {
  const res = await fetch(`${API_URL}/entities`, { signal });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (await res.json()) as EntityRef[];
}

export interface ConversationSummary {
  id: string;
  title: string;
  updated_at: string;
  message_count: number;
}

export interface StoredMessage {
  role: "user" | "assistant";
  content: string;
  error: string | null;
  model: string | null;
  created_at: string;
  tools: { name: string; ok: boolean }[];
  entities: string[];
}

export interface ConversationDetail {
  id: string;
  title: string;
  model: string | null;
  messages: StoredMessage[];
}

export async function fetchConversations(signal?: AbortSignal) {
  const res = await fetch(`${API_URL}/conversations`, { signal });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (await res.json()) as ConversationSummary[];
}

export async function fetchConversation(id: string, signal?: AbortSignal) {
  const res = await fetch(`${API_URL}/conversations/${id}`, { signal });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return (await res.json()) as ConversationDetail;
}

export async function deleteConversation(id: string) {
  const res = await fetch(`${API_URL}/conversations/${id}`, { method: "DELETE" });
  if (!res.ok && res.status !== 404) throw new Error(`${res.status} ${res.statusText}`);
}

/**
 * Send one message; the server loads earlier turns of `conversationId` from its own database.
 * `onEvent` fires for each server-sent event as it arrives (the first is `conversation`).
 */
export async function streamChat(
  message: string,
  conversationId: string | null,
  model: string | undefined,
  onEvent: (event: AgentEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, conversation_id: conversationId, model }),
    signal,
  });
  if (!res.ok || !res.body) {
    const detail = await res.json().catch(() => null);
    const message =
      typeof detail?.detail === "string" ? detail.detail : `The server answered ${res.status}.`;
    onEvent({ type: "error", data: { message } });
    return;
  }

  await readServerEvents(res.body, (type, data) => onEvent({ type, data } as AgentEvent));
}

/** Parse a server-sent event stream (`event:` + one JSON `data:` line per event). */
export async function readServerEvents(
  body: ReadableStream<Uint8Array<ArrayBuffer>>,
  onEvent: (type: string, data: unknown) => void,
): Promise<void> {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const type = raw.match(/^event: (.+)$/m)?.[1];
      const data = raw.match(/^data: (.*)$/m)?.[1];
      if (type && data) onEvent(type, JSON.parse(data));
      boundary = buffer.indexOf("\n\n");
    }
  }
}
