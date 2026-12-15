import { API_URL } from "@/lib/api";
import type { ModelStatus } from "@/lib/chat";

export type ProviderId = "anthropic" | "openai" | "lm_studio";
export type KeyProvider = Exclude<ProviderId, "lm_studio">;

export interface KeyStatus {
  provider: KeyProvider;
  label: string;
  env_var: string;
  configured: boolean;
  source: "environment" | "keychain" | null;
  hint: string | null; // "••••abcd" — the full key is never sent back to the browser
}

export interface AppSettings {
  keys: KeyStatus[];
  models: ModelStatus[];
  default_model: string;
  lm_studio_servers: LmServer[];
  providers: string[];
}

/** One LM Studio server: any address (this PC, another port, another machine). */
export interface LmServer {
  id: string;
  name: string;
  base_url: string;
  key_configured: boolean; // an optional key, kept in the OS credential store
  key_hint: string | null;
  local: boolean; // this computer: traffic never leaves it
  encrypted: boolean; // HTTPS or local; false = plain text across the network
}

/** Client-side mirror of the backend's check, for warnings while an address is being typed. */
export function isPlainRemote(url: string): boolean {
  try {
    const u = new URL(url.trim());
    const host = u.hostname.replace(/^\[|\]$/g, "").toLowerCase();
    // Only "localhost" and literal loopback IPs: other names can be pointed anywhere.
    const local = host === "localhost" || host === "::1" || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host);
    return u.protocol === "http:" && !local;
  } catch {
    return false;
  }
}

export interface LmDiscovery {
  server: string;
  models: string[];
  tool_use: string[]; // models LM Studio marks as trained for tool use
  capabilities_known: boolean;
  connected: boolean;
  message: string;
}

export const LM_PREFIX = "lm_studio/";

/** "lm_studio/<server>/<model id>" → its parts; null for any other provider's model. */
export function parseLmModel(name: string): { server: string; model: string } | null {
  if (!name.startsWith(LM_PREFIX)) return null;
  const rest = name.slice(LM_PREFIX.length);
  const slash = rest.indexOf("/");
  return slash > 0 ? { server: rest.slice(0, slash), model: rest.slice(slash + 1) } : null;
}

export interface ProviderInfo {
  id: ProviderId;
  label: string;
  kind: "api_key" | "local";
  description: string;
  key_url: string | null;
}

export interface Discovery {
  provider: KeyProvider;
  models: string[];
  source: "provider" | "suggested";
  connected: boolean;
  message: string;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail.map((d: { msg?: string }) => d.msg).filter(Boolean).join("; ")
          : `The server answered ${res.status}.`;
    throw new Error(message);
  }
  return body as T;
}

/** One of the chat agent's tools, as the model sees it (from the agent's own registry). */
export interface AgentTool {
  name: string;
  description: string;
  capability: "structured" | "graph" | "semantic";
  parameters: string[];
}

export const fetchSettings = () => request<AppSettings>("/settings");
export const fetchAgentTools = () => request<AgentTool[]>("/agent/tools");
export const fetchProviders = () => request<ProviderInfo[]>("/settings/providers");

/** Asks the provider which models this key/server can use; doubles as a free key check. */
export const discoverModels = (provider: KeyProvider) =>
  request<Discovery>(`/settings/providers/${provider}/models`);

/** Asks one LM Studio server which models it can serve. Free: nothing is generated. */
export const discoverLmModels = (server: string) =>
  request<LmDiscovery>(`/settings/lm-studio/models?server=${encodeURIComponent(server)}`);

/** Replaces the server list. A server left out is removed with its models and key. */
export const saveLmServers = (servers: { id?: string; name: string; base_url: string }[]) =>
  request<AppSettings>("/settings/lm-studio/servers", { method: "PUT", body: JSON.stringify({ servers }) });

export const saveLmKey = (server: string, key: string) =>
  request<LmServer>(`/settings/lm-studio/servers/${encodeURIComponent(server)}/key`, {
    method: "PUT",
    body: JSON.stringify({ key }),
  });

export const deleteLmKey = (server: string) =>
  request<LmServer>(`/settings/lm-studio/servers/${encodeURIComponent(server)}/key`, { method: "DELETE" });

/** The only time a key leaves the page: one request to the local backend, then it's forgotten. */
export const saveKey = (provider: KeyProvider, key: string) =>
  request<KeyStatus>(`/settings/keys/${provider}`, { method: "PUT", body: JSON.stringify({ key }) });

export const deleteKey = (provider: KeyProvider) =>
  request<KeyStatus>(`/settings/keys/${provider}`, { method: "DELETE" });

export const saveModels = (models: string[]) =>
  request<AppSettings>("/settings/models", { method: "PUT", body: JSON.stringify({ models }) });
