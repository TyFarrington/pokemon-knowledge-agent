"use client";

import { Bot, ChevronDown, Cpu, Eye, EyeOff, KeyRound, Search, Server, Wrench } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { LmStudioServers, type LmDiscoveryState } from "@/components/side-panel/lm-studio-servers";
import { ModelList } from "@/components/side-panel/model-list";
import { PanelSection } from "@/components/side-panel/panel-section";
import { useSidePanel } from "@/components/side-panel/side-panel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import {
  deleteKey,
  discoverLmModels,
  discoverModels,
  fetchAgentTools,
  fetchProviders,
  fetchSettings,
  parseLmModel,
  saveKey,
  saveModels,
  type AgentTool,
  type AppSettings,
  type Discovery,
  type KeyProvider,
  type KeyStatus,
  type LmDiscovery,
  type ProviderId,
  type ProviderInfo,
} from "@/lib/settings";

// Neutral monogram tints, so we don't imitate provider logos.
const MONOGRAM: Record<ProviderId, string> = {
  anthropic: "#E8C9A0",
  openai: "#8FD3C1",
  lm_studio: "#C9D1FF",
};
const EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5";

type Status = { tone: "ok" | "warn" | "off" | "busy"; label: string };
type DiscoveryState = { result: Discovery | null; loading: boolean; at: Date | null };

export function ModelSettings() {
  const { modelsChanged } = useSidePanel();
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [selected, setSelected] = useState<ProviderId>("anthropic");
  const [discovery, setDiscovery] = useState<Partial<Record<KeyProvider, DiscoveryState>>>({});
  const [lmDiscovery, setLmDiscovery] = useState<Record<string, LmDiscoveryState>>({});
  const [loadError, setLoadError] = useState<string | null>(null);
  const [tools, setTools] = useState<AgentTool[] | null>(null);
  const [toolsError, setToolsError] = useState<string | null>(null);

  useEffect(() => {
    fetchAgentTools()
      .then(setTools)
      .catch((e: Error) => setToolsError(e.message));
  }, []);

  const discoverLm = useCallback(async (server: string): Promise<LmDiscovery> => {
    setLmDiscovery((d) => ({ ...d, [server]: { result: d[server]?.result ?? null, loading: true } }));
    let result: LmDiscovery;
    try {
      result = await discoverLmModels(server);
    } catch (e) {
      result = { server, models: [], tool_use: [], capabilities_known: false, connected: false, message: (e as Error).message };
    }
    setLmDiscovery((d) => ({ ...d, [server]: { result, loading: false } }));
    return result;
  }, []);

  const discover = useCallback(async (id: KeyProvider): Promise<Discovery> => {
    setDiscovery((d) => ({ ...d, [id]: { result: d[id]?.result ?? null, loading: true, at: d[id]?.at ?? null } }));
    let result: Discovery;
    try {
      result = await discoverModels(id);
    } catch (e) {
      result = { provider: id, models: [], source: "suggested", connected: false, message: (e as Error).message };
    }
    setDiscovery((d) => ({ ...d, [id]: { result, loading: false, at: new Date() } }));
    return result;
  }, []);

  useEffect(() => {
    Promise.all([fetchSettings(), fetchProviders()])
      .then(([s, p]) => {
        setSettings(s);
        setProviders(p);
        p.forEach((provider) => {
          if (provider.id === "lm_studio") s.lm_studio_servers.forEach((server) => void discoverLm(server.id));
          else void discover(provider.id);
        });
      })
      .catch((e: Error) => setLoadError(e.message));
  }, [discover, discoverLm]);

  /** Save the enabled-model list; toasts on failure. Returns the new settings or null. */
  const persistModels = useCallback(
    async (models: string[], success?: string) => {
      if (!settings) return null;
      try {
        const next = await saveModels(models);
        setSettings(next);
        modelsChanged();
        if (success) toast.success(success);
        return next;
      } catch (e) {
        toast.error((e as Error).message);
        return null;
      }
    },
    [settings, modelsChanged],
  );

  if (loadError) {
    return (
      <Shell>
        <p className="text-sm text-dust">
          Settings didn&apos;t load: {loadError}. Start the backend with{" "}
          <code className="text-starlight">uv run uvicorn app.main:app</code> in backend/.
        </p>
      </Shell>
    );
  }
  if (!settings || providers.length === 0) {
    return (
      <Shell>
        <p className="text-sm text-dust">Loading providers…</p>
      </Shell>
    );
  }

  const keyFor = (id: ProviderId) => settings.keys.find((k) => k.provider === id);
  const statusFor = (p: ProviderInfo): Status => {
    if (p.id === "lm_studio") {
      const states = settings.lm_studio_servers.map((s) => lmDiscovery[s.id]);
      if (states.length === 0) return { tone: "off", label: "Not set up" };
      if (states.some((d) => d?.result?.connected)) return { tone: "ok", label: "Running" };
      if (states.some((d) => !d || d.loading)) return { tone: "busy", label: "Checking…" };
      return { tone: "off", label: "Offline" };
    }
    const d = discovery[p.id];
    if (!d || d.loading) return { tone: "busy", label: "Checking…" };
    if (d.result?.connected) return { tone: "ok", label: p.kind === "local" ? "Running" : "Connected" };
    if (p.kind === "local") return { tone: "off", label: "Offline" };
    if (!keyFor(p.id)?.configured) return { tone: "off", label: "No key" };
    return { tone: "warn", label: "Check key" };
  };
  const provider = providers.find((p) => p.id === selected) ?? providers[0];
  const providersSummary = providers.map((p) => `${p.label} ${statusFor(p).label.toLowerCase()}`).join(" · ");
  const lmStatus = statusFor(providers.find((p) => p.id === "lm_studio") ?? providers[0]);

  return (
    <>
      <PanelSection
        id="agent"
        icon={<Bot className="size-4.5" aria-hidden />}
        title="Agent setup"
        summary={`${settings.default_model} · ${tools ? `${tools.length} tools` : "tools loading…"}`}
        defaultOpen
      >
        <DefaultsCard
          settings={settings}
          providers={providers}
          lmOffline={lmStatus.label === "Offline" || lmStatus.label === "Not set up"}
          onDefault={persistModels}
        />
        <ToolList tools={tools} error={toolsError} />
      </PanelSection>

      <PanelSection
        id="providers"
        icon={<Server className="size-4.5" aria-hidden />}
        title="Model providers"
        summary={providersSummary}
      >
        <ProvidersIntro />
        <div className="glass overflow-hidden rounded-[18px]">
          <nav
            aria-label="Model providers"
            className="flex gap-1 overflow-x-auto border-b border-white/[0.06] p-2"
          >
            {providers.map((p) => {
              const active = p.id === provider.id;
              return (
                <button
                  key={p.id}
                  onClick={() => setSelected(p.id)}
                  aria-current={active ? "true" : undefined}
                  className={`flex min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2.5 py-2 text-left transition ${
                    active ? "bg-white/[0.08]" : "hover:bg-white/[0.04]"
                  }`}
                >
                  <Monogram id={p.id} label={p.label} size={28} />
                  <span className="min-w-0">
                    <span className="block truncate font-display text-sm font-semibold text-starlight">{p.label}</span>
                    <StatusText status={statusFor(p)} />
                  </span>
                </button>
              );
            })}
          </nav>

          <ProviderPanel
            key={provider.id}
            provider={provider}
            status={statusFor(provider)}
            keyStatus={keyFor(provider.id)}
            settings={settings}
            discovery={provider.id === "lm_studio" ? undefined : discovery[provider.id]}
            onSettings={(s) => {
              setSettings(s);
              modelsChanged(); // key or server changed: model readiness changed
            }}
            onDiscover={() => discover(provider.id as KeyProvider)}
            onPersistModels={persistModels}
            lmDiscovery={lmDiscovery}
            onDiscoverLm={discoverLm}
          />
        </div>
      </PanelSection>
    </>
  );
}

function ProvidersIntro() {
  return (
    <p className="text-sm text-dust">
      Connect a provider, then switch on the models the chat can use. Keys stay in this computer&apos;s
      credential store, never in the browser or project files.
    </p>
  );
}

/** Loading and error states, before providers are known. */
function Shell({ children }: { children: React.ReactNode }) {
  return (
    <PanelSection id="providers" icon={<Server className="size-4.5" aria-hidden />} title="Model providers" defaultOpen>
      <ProvidersIntro />
      {children}
    </PanelSection>
  );
}

const CAPABILITY_LABEL: Record<AgentTool["capability"], string> = {
  structured: "Database lookup",
  semantic: "Semantic search",
  graph: "Knowledge graph",
};

/** The agent's tools, as the model sees them, so it's clear what the chat can look up. Folded by
 * default: it's reference, and a long list pushes the model settings out of view. */
function ToolList({ tools, error }: { tools: AgentTool[] | null; error: string | null }) {
  return (
    <details className="group/tools">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-lg py-1 text-sm text-dust hover:text-starlight [&::-webkit-details-marker]:hidden">
        <Wrench className="size-4" aria-hidden />
        <span className="flex-1">
          Available tools{tools ? ` (${tools.length})` : ""}
          <span className="ml-1.5 text-xs text-dust/70 group-open/tools:hidden">Show</span>
          <span className="ml-1.5 hidden text-xs text-dust/70 group-open/tools:inline">Hide</span>
        </span>
        <ChevronDown className="size-4 shrink-0 transition-transform group-open/tools:rotate-180" aria-hidden />
      </summary>
      <div className="mt-2">
        {error ? (
          <p className="text-sm text-dust">Tools didn&apos;t load: {error}</p>
        ) : !tools ? (
          <p className="text-sm text-dust">Loading tools…</p>
        ) : (
          <ul className="divide-y divide-white/[0.06] overflow-hidden rounded-[14px] border border-white/[0.08]">
            {tools.map((t) => (
              <li key={t.name}>
                {/* One line per tool; click for what it does (the description the model reads). */}
                <details className="group/tool">
                  <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 hover:bg-white/[0.04] [&::-webkit-details-marker]:hidden">
                    <code className="min-w-0 flex-1 truncate font-mono text-sm text-starlight">{t.name}</code>
                    <Badge variant="secondary">{CAPABILITY_LABEL[t.capability]}</Badge>
                    <ChevronDown className="size-4 shrink-0 text-dust transition-transform group-open/tool:rotate-180" aria-hidden />
                  </summary>
                  <div className="px-3 pb-2.5">
                    <p className="text-xs leading-relaxed text-dust">{t.description}</p>
                    {t.parameters.length > 0 && (
                      <p className="mt-1 font-mono text-[11px] text-dust/80">({t.parameters.join(", ")})</p>
                    )}
                  </div>
                </details>
              </li>
            ))}
          </ul>
        )}
      </div>
    </details>
  );
}

/** Open the Model providers section and bring it into view: that's where models are switched on. */
function openProviders() {
  const section = document.getElementById("panel-providers");
  if (!(section instanceof HTMLDetailsElement)) return;
  section.open = true; // its toggle handler remembers this, like a click
  section.scrollIntoView({ behavior: "smooth", block: "start" });
}

function DefaultsCard({
  settings,
  providers,
  lmOffline,
  onDefault,
}: {
  settings: AppSettings;
  providers: ProviderInfo[];
  lmOffline: boolean;
  onDefault: (models: string[], success?: string) => Promise<AppSettings | null>;
}) {
  const names = settings.models.map((m) => m.name);
  const byProvider = providers
    .map((p) => ({ provider: p, models: settings.models.filter((m) => m.name.startsWith(`${p.id}/`)) }))
    .filter((g) => g.models.length > 0);
  const current = settings.models.find((m) => m.name === settings.default_model);
  const problem = settings.default_model.startsWith("lm_studio/")
    ? lmOffline && "LM Studio isn't running, so chat can't answer. Start its server, or pick another model."
    : current && !current.ready && "This model needs an API key. Add one under Model providers, or pick another model.";

  return (
    <section aria-label="Defaults" className="glass grid gap-4 rounded-[18px] p-4">
      <div className="min-w-0">
        <p className="mb-2 flex items-center gap-2 text-sm text-dust">
          <Cpu className="size-4" aria-hidden />
          Default chat model
        </p>
        <Select
          value={settings.default_model}
          onValueChange={(value) =>
            onDefault([value, ...names.filter((n) => n !== value)], `Default chat model: ${value}`)
          }
        >
          <SelectTrigger className="h-11 w-full font-mono text-sm" aria-label="Default chat model">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {byProvider.map(({ provider, models }) => (
              <SelectGroup key={provider.id}>
                <SelectLabel>{provider.label}</SelectLabel>
                {models.map((m) => {
                  const lm = parseLmModel(m.name);
                  const server = lm && settings.lm_studio_servers.find((s) => s.id === lm.server);
                  return (
                    <SelectItem key={m.name} value={m.name} className="font-mono text-sm">
                      {lm ? lm.model : m.name.slice(provider.id.length + 1)}
                      {lm && <span className="ml-2 font-sans text-xs text-dust">{server?.name ?? lm.server}</span>}
                      {!m.ready && (
                        <span className="ml-2 font-sans text-xs text-dust">{lm ? "server removed" : "needs key"}</span>
                      )}
                    </SelectItem>
                  );
                })}
              </SelectGroup>
            ))}
          </SelectContent>
        </Select>
        {problem && (
          <p role="status" className="mt-1.5 text-xs text-[#FFD95A]">
            {problem}
          </p>
        )}
        <p className="mt-1.5 text-xs text-dust">
          Lists the models you&apos;ve switched on.{" "}
          <button
            type="button"
            onClick={openProviders}
            className="text-cyan underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-cyan"
          >
            Switch on more models
          </button>
        </p>
      </div>
      <div className="min-w-0">
        <p className="mb-2 flex items-center gap-2 text-sm text-dust">
          <Search className="size-4" aria-hidden />
          Semantic search embeddings
        </p>
        <div className="flex h-11 items-center gap-2 rounded-lg border border-input bg-input/30 px-3">
          <span className="min-w-0 flex-1 truncate font-mono text-sm text-starlight">{EMBEDDING_MODEL}</span>
          <Badge variant="secondary">On this PC</Badge>
        </div>
        <p className="mt-1.5 text-xs text-dust">Runs locally. No key, and searches never leave your computer.</p>
      </div>
    </section>
  );
}

function ProviderPanel({
  provider,
  status,
  keyStatus,
  settings,
  discovery,
  onSettings,
  onDiscover,
  onPersistModels,
  lmDiscovery,
  onDiscoverLm,
}: {
  provider: ProviderInfo;
  status: Status;
  keyStatus: KeyStatus | undefined;
  settings: AppSettings;
  discovery: DiscoveryState | undefined;
  onSettings: (s: AppSettings) => void;
  onDiscover: () => Promise<Discovery>;
  onPersistModels: (models: string[], success?: string) => Promise<AppSettings | null>;
  lmDiscovery: Record<string, LmDiscoveryState>;
  onDiscoverLm: (server: string) => Promise<LmDiscovery>;
}) {
  /** Validate after a credential change and report the outcome as a toast. */
  const verify = async () => {
    const result = await onDiscover();
    if (result.connected) toast.success(`${provider.label}: ${result.message}`);
    else toast.error(`${provider.label}: ${result.message}`);
  };

  return (
    <section aria-labelledby={`${provider.id}-title`} className="min-w-0 p-4">
      <header className="flex flex-wrap items-start gap-4">
        <Monogram id={provider.id} label={provider.label} size={40} />
        <div className="min-w-0 flex-1">
          <h4 id={`${provider.id}-title`} className="font-display text-lg font-bold text-starlight">
            {provider.label}
          </h4>
          <p className="mt-0.5 text-sm text-dust">{provider.description}</p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <StatusPill status={status} />
          {discovery?.at && !discovery.loading && (
            <span className="text-xs text-dust">
              Checked {discovery.at.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}
            </span>
          )}
        </div>
      </header>

      <div className="mt-6 space-y-7">
        {provider.id === "lm_studio" ? (
          <LmStudioServers
            settings={settings}
            discovery={lmDiscovery}
            onDiscover={onDiscoverLm}
            onSettings={onSettings}
            onPersistModels={onPersistModels}
          />
        ) : (
          <>
            {keyStatus && <KeyField provider={provider} keyStatus={keyStatus} onSettings={onSettings} onVerify={verify} />}
            <ModelList
              label={provider.label}
              prefix={`${provider.id}/`}
              settings={settings}
              loading={!discovery || discovery.loading}
              result={
                discovery?.result
                  ? {
                      models: discovery.result.models,
                      message:
                        discovery.result.source === "suggested"
                          ? `${discovery.result.message} Showing common models for now.`
                          : discovery.result.message,
                      toolUse: null,
                    }
                  : null
              }
              onRefresh={verify}
              onPersistModels={onPersistModels}
            />
          </>
        )}
      </div>
    </section>
  );
}

function FieldLabel({ htmlFor, icon, children }: { htmlFor?: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <label htmlFor={htmlFor} className="flex items-center gap-2 font-display text-[15px] font-semibold text-starlight">
      {icon}
      {children}
    </label>
  );
}

function KeyField({
  provider,
  keyStatus,
  onSettings,
  onVerify,
}: {
  provider: ProviderInfo;
  keyStatus: KeyStatus;
  onSettings: (s: AppSettings) => void;
  onVerify: () => Promise<void>;
}) {
  const id = useId();
  const [editing, setEditing] = useState(!keyStatus.configured);
  const [draft, setDraft] = useState("");
  const [reveal, setReveal] = useState(false);
  const [busy, setBusy] = useState(false);
  const fromEnv = keyStatus.source === "environment";

  const save = async () => {
    setBusy(true);
    try {
      await saveKey(keyStatus.provider, draft);
      setDraft(""); // the page never keeps a copy
      setReveal(false);
      setEditing(false);
      onSettings(await fetchSettings());
      await onVerify(); // validates by listing models, then toasts the result
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    try {
      await deleteKey(keyStatus.provider);
      onSettings(await fetchSettings());
      setEditing(true);
      toast(`${provider.label} key removed from the credential store.`);
      await onVerify();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2">
      <FieldLabel htmlFor={id} icon={<KeyRound className="size-4 text-dust" aria-hidden />}>
        API key
      </FieldLabel>

      {fromEnv ? (
        <p className="rounded-lg border border-input bg-input/30 px-4 py-3 text-sm text-dust">
          Using <span className="font-mono text-starlight">{keyStatus.hint}</span> from{" "}
          <code className="text-starlight">{keyStatus.env_var}</code> in .env. Remove it there to manage
          the key here.
        </p>
      ) : editing ? (
        <form
          className="flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.trim()) void save();
          }}
        >
          <div className="relative min-w-0 flex-1">
            <Input
              id={id}
              type={reveal ? "text" : "password"}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              placeholder={`Paste your ${provider.label} API key`}
              autoComplete="off"
              autoCorrect="off"
              autoCapitalize="off"
              spellCheck={false}
              data-1p-ignore
              data-lpignore="true"
              className="h-11 pr-11 font-mono placeholder:font-sans"
            />
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => setReveal((r) => !r)}
                  aria-label={reveal ? "Hide key" : "Show key"}
                  aria-pressed={reveal}
                  disabled={!draft}
                  className="absolute top-1.5 right-1.5"
                >
                  {reveal ? <EyeOff /> : <Eye />}
                </Button>
              </TooltipTrigger>
              <TooltipContent>{reveal ? "Hide key" : "Show key"}</TooltipContent>
            </Tooltip>
          </div>
          <Button type="submit" disabled={!draft.trim() || busy} className="h-11 px-5 font-display font-semibold">
            {busy ? "Saving…" : "Save"}
          </Button>
          {keyStatus.configured && (
            <Button
              type="button"
              variant="ghost"
              className="h-11"
              onClick={() => {
                setEditing(false);
                setDraft("");
              }}
            >
              Cancel
            </Button>
          )}
        </form>
      ) : (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-input bg-input/30 py-1.5 pr-1.5 pl-4">
          <span className="flex-1 font-mono text-sm tracking-wider text-starlight">{keyStatus.hint}</span>
          <Button variant="ghost" size="sm" onClick={() => setEditing(true)}>
            Replace
          </Button>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button variant="ghost" size="sm" disabled={busy} className="text-dust hover:text-destructive">
                Remove
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Remove the {provider.label} key?</AlertDialogTitle>
                <AlertDialogDescription>
                  It will be deleted from this computer&apos;s credential store. Chat can&apos;t use {provider.label}{" "}
                  models until you add a key again.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Keep key</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={() => void remove()}>
                  Remove key
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      )}

      <p className="text-xs text-dust">
        {fromEnv
          ? "Keys in .env take priority over saved ones."
          : keyStatus.configured
            ? "Saved in this computer's credential store."
            : "Your key will be saved in this computer's credential store, not in the browser."}
        {provider.key_url && !keyStatus.configured && (
          <>
            {" "}
            <a href={provider.key_url} target="_blank" rel="noreferrer" className="text-cyan hover:underline">
              Get an API key
            </a>
          </>
        )}
      </p>
    </div>
  );
}

function Monogram({ id, label, size }: { id: ProviderId; label: string; size: number }) {
  const color = MONOGRAM[id];
  return (
    <span
      aria-hidden
      className="grid shrink-0 place-items-center rounded-xl font-display font-bold"
      style={{
        width: size,
        height: size,
        fontSize: size * 0.44,
        color,
        background: `color-mix(in oklab, ${color} 14%, transparent)`,
        boxShadow: `inset 0 0 0 1px color-mix(in oklab, ${color} 35%, transparent)`,
      }}
    >
      {label[0]}
    </span>
  );
}

const TONE: Record<Status["tone"], string> = {
  ok: "#3DDC97",
  warn: "#FFD95A",
  off: "#8A90B8",
  busy: "#5CE1E6",
};

function StatusText({ status }: { status: Status }) {
  return (
    <span className="flex items-center gap-1.5 text-xs text-dust">
      <span aria-hidden className="size-1.5 rounded-full" style={{ backgroundColor: TONE[status.tone] }} />
      {status.label}
    </span>
  );
}

function StatusPill({ status }: { status: Status }) {
  const color = TONE[status.tone];
  return (
    <span
      className="flex items-center gap-2 rounded-full px-3 py-1 text-sm"
      style={{ color, background: `color-mix(in oklab, ${color} 12%, transparent)` }}
    >
      <span aria-hidden className="size-2 rounded-full" style={{ backgroundColor: color, boxShadow: `0 0 8px ${color}` }} />
      {status.label}
    </span>
  );
}
