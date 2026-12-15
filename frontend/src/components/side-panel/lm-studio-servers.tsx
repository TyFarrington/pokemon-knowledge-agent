"use client";

import { KeyRound, Pencil, Plus, Server, ShieldAlert, Trash2 } from "lucide-react";
import { useId, useState } from "react";
import { toast } from "sonner";

import { ModelList } from "@/components/side-panel/model-list";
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
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  deleteLmKey,
  fetchSettings,
  isPlainRemote,
  LM_PREFIX,
  saveLmKey,
  saveLmServers,
  type AppSettings,
  type LmDiscovery,
  type LmServer,
} from "@/lib/settings";

export type LmDiscoveryState = { result: LmDiscovery | null; loading: boolean };

const TONE = { ok: "#3DDC97", off: "#8A90B8", busy: "#5CE1E6" } as const;

/**
 * LM Studio servers: as many as the user runs, each at its own address (this PC on any port,
 * another machine on the network) with an optional API key. Each server lists its own models.
 */
export function LmStudioServers({
  settings,
  discovery,
  onDiscover,
  onSettings,
  onPersistModels,
}: {
  settings: AppSettings;
  discovery: Record<string, LmDiscoveryState>;
  onDiscover: (serverId: string) => Promise<LmDiscovery>;
  onSettings: (s: AppSettings) => void;
  onPersistModels: (models: string[], success?: string) => Promise<AppSettings | null>;
}) {
  const [adding, setAdding] = useState(false);
  const servers = settings.lm_studio_servers;

  /** Save a new server list, then check the server that changed. */
  const saveServers = async (
    next: { id?: string; name: string; base_url: string }[],
    check?: (saved: LmServer[]) => LmServer | undefined,
    success?: string,
  ) => {
    try {
      const saved = await saveLmServers(next);
      onSettings(saved);
      if (success) toast.success(success);
      const target = check?.(saved.lm_studio_servers);
      if (target) await onDiscover(target.id);
      return true;
    } catch (e) {
      toast.error((e as Error).message);
      return false;
    }
  };

  const plain = (s: LmServer) => ({ id: s.id, name: s.name, base_url: s.base_url });

  return (
    <div className="space-y-4">
      <p className="text-sm leading-relaxed text-dust">
        In LM Studio, open the Developer tab and start the server, then load a model marked for tool use. Running it on
        another machine? Turn on serving on the local network there and add its address here.
      </p>

      {servers.length === 0 && (
        <p className="rounded-xl border border-dashed border-white/10 px-4 py-5 text-center text-sm text-dust">
          No LM Studio servers yet. Add one to use local models.
        </p>
      )}

      {servers.map((server) => (
        <ServerCard
          key={server.id}
          server={server}
          state={discovery[server.id]}
          settings={settings}
          onDiscover={() => onDiscover(server.id)}
          onSave={(name, base_url) =>
            saveServers(
              servers.map((s) => (s.id === server.id ? { id: s.id, name, base_url } : plain(s))),
              (saved) => saved.find((s) => s.id === server.id),
              `${name} saved`,
            )
          }
          onRemove={() =>
            saveServers(
              servers.filter((s) => s.id !== server.id).map(plain),
              undefined,
              `${server.name} removed`,
            )
          }
          onSettings={onSettings}
          onPersistModels={onPersistModels}
        />
      ))}

      {adding ? (
        <ServerForm
          submitLabel="Add server"
          onCancel={() => setAdding(false)}
          onSubmit={async (name, base_url) => {
            const before = new Set(servers.map((s) => s.id));
            const ok = await saveServers(
              [...servers.map(plain), { name, base_url }],
              (saved) => saved.find((s) => !before.has(s.id)),
              `${name} added`,
            );
            if (ok) setAdding(false);
          }}
        />
      ) : (
        <Button variant="outline" className="h-10 w-full" onClick={() => setAdding(true)} disabled={servers.length >= 8}>
          <Plus aria-hidden />
          Add an LM Studio server
        </Button>
      )}
    </div>
  );
}

function ServerCard({
  server,
  state,
  settings,
  onDiscover,
  onSave,
  onRemove,
  onSettings,
  onPersistModels,
}: {
  server: LmServer;
  state: LmDiscoveryState | undefined;
  settings: AppSettings;
  onDiscover: () => Promise<LmDiscovery>;
  onSave: (name: string, baseUrl: string) => Promise<boolean>;
  onRemove: () => Promise<boolean>;
  onSettings: (s: AppSettings) => void;
  onPersistModels: (models: string[], success?: string) => Promise<AppSettings | null>;
}) {
  const [editing, setEditing] = useState(false);
  const prefix = `${LM_PREFIX}${server.id}/`;
  const enabledHere = settings.models.filter((m) => m.name.startsWith(prefix)).length;
  const loading = !state || state.loading;
  const result = state?.result ?? null;
  const tone = loading ? TONE.busy : result?.connected ? TONE.ok : TONE.off;
  const statusLabel = loading ? "Checking…" : result?.connected ? "Running" : "Offline";

  const refresh = async () => {
    const r = await onDiscover();
    if (r.connected) toast.success(`${server.name}: ${r.message}`);
    else toast.error(`${server.name}: ${r.message}`);
  };

  return (
    <section aria-label={`LM Studio server ${server.name}`} className="space-y-4 rounded-[16px] border border-white/[0.08] p-4">
      {editing ? (
        <ServerForm
          initialName={server.name}
          initialUrl={server.base_url}
          submitLabel="Save"
          onCancel={() => setEditing(false)}
          onSubmit={async (name, url) => {
            if (await onSave(name, url)) setEditing(false);
          }}
        />
      ) : (
        <header className="flex items-start gap-3">
          <Server className="mt-0.5 size-4 shrink-0 text-dust" aria-hidden />
          <div className="min-w-0 flex-1">
            <p className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm font-semibold text-starlight">
              <span className="truncate">{server.name}</span>
              <span className="flex items-center gap-1.5 text-xs font-normal whitespace-nowrap" style={{ color: tone }}>
                <span aria-hidden className="size-1.5 rounded-full" style={{ backgroundColor: tone }} />
                {statusLabel}
              </span>
              {!server.encrypted && (
                <span
                  className="flex items-center gap-1 text-xs font-normal whitespace-nowrap text-[#FFD95A]"
                  title="This server is on another machine over plain HTTP: chat messages (and its key, if any) cross your network unencrypted. Use it on networks you trust, or put it behind HTTPS."
                >
                  <ShieldAlert className="size-3.5" aria-hidden />
                  Not encrypted
                </span>
              )}
            </p>
            <p className="truncate font-mono text-xs text-dust" title={server.base_url}>
              {server.base_url}
            </p>
          </div>
          <Button variant="ghost" size="icon" className="size-8 text-dust" onClick={() => setEditing(true)} aria-label={`Edit ${server.name}`}>
            <Pencil aria-hidden />
          </Button>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button variant="ghost" size="icon" className="size-8 text-dust hover:text-destructive" aria-label={`Remove ${server.name}`}>
                <Trash2 aria-hidden />
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Remove {server.name}?</AlertDialogTitle>
                <AlertDialogDescription>
                  The app stops using this server.
                  {enabledHere > 0 && ` Its ${enabledHere} enabled model${enabledHere === 1 ? "" : "s"} will be switched off.`}
                  {server.key_configured && " Its saved API key is deleted from this computer's credential store."} LM
                  Studio itself isn&apos;t changed.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Keep server</AlertDialogCancel>
                <AlertDialogAction variant="destructive" onClick={() => void onRemove()}>
                  Remove server
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </header>
      )}

      <ServerKey server={server} onSettings={onSettings} onChanged={refresh} />

      <ModelList
        label={server.name}
        prefix={prefix}
        settings={settings}
        loading={loading}
        result={
          result && {
            models: result.models,
            message: result.message,
            toolUse: result.capabilities_known ? new Set(result.tool_use) : null,
          }
        }
        onRefresh={refresh}
        onPersistModels={onPersistModels}
      />
    </section>
  );
}

function ServerForm({
  initialName = "",
  initialUrl = "",
  submitLabel,
  onSubmit,
  onCancel,
}: {
  initialName?: string;
  initialUrl?: string;
  submitLabel: string;
  onSubmit: (name: string, baseUrl: string) => Promise<void>;
  onCancel: () => void;
}) {
  const nameId = useId();
  const urlId = useId();
  const [name, setName] = useState(initialName);
  const [url, setUrl] = useState(initialUrl);
  const [busy, setBusy] = useState(false);

  return (
    <form
      className="space-y-3 rounded-[16px] border border-cyan/20 bg-cyan/[0.025] p-4"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!url.trim()) return;
        setBusy(true);
        await onSubmit(name.trim() || "LM Studio", url.trim());
        setBusy(false);
      }}
    >
      <div className="grid gap-3 sm:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)]">
        <div className="space-y-1.5">
          <label htmlFor={nameId} className="text-xs text-dust">
            Name
          </label>
          <Input id={nameId} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. GPU box" maxLength={40} className="h-10" />
        </div>
        <div className="space-y-1.5">
          <label htmlFor={urlId} className="text-xs text-dust">
            Server address
          </label>
          <Input
            id={urlId}
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://localhost:1234"
            spellCheck={false}
            autoComplete="off"
            required
            className="h-10 font-mono placeholder:font-sans"
          />
        </div>
      </div>
      <p className="text-xs text-dust">
        Any address works: this computer on another port, or another machine such as http://192.168.1.20:1234.
      </p>
      {isPlainRemote(url) && (
        <p className="flex gap-1.5 text-xs text-[#FFD95A]">
          <ShieldAlert className="mt-px size-3.5 shrink-0" aria-hidden />
          Another machine over plain HTTP: chat messages (and a key, if this server needs one) cross your network
          unencrypted. Fine on a network you trust; otherwise put the server behind HTTPS.
        </p>
      )}
      {initialUrl && url.trim() !== initialUrl && (
        <p className="text-xs text-dust">Changing the address removes this server&apos;s saved API key.</p>
      )}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" disabled={!url.trim() || busy} className="font-display font-semibold">
          {busy ? "Saving…" : submitLabel}
        </Button>
      </div>
    </form>
  );
}

/** Optional per-server API key, for servers that require one. Never read back, only a hint. */
function ServerKey({
  server,
  onSettings,
  onChanged,
}: {
  server: LmServer;
  onSettings: (s: AppSettings) => void;
  onChanged: () => Promise<void>;
}) {
  const id = useId();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await fn();
      setDraft(""); // the page never keeps a copy
      setEditing(false);
      onSettings(await fetchSettings());
      toast(done);
      await onChanged();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (editing)
    return (
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (draft.trim()) void act(() => saveLmKey(server.id, draft.trim()), `${server.name} key saved`);
        }}
      >
        <label htmlFor={id} className="sr-only">
          API key for {server.name}
        </label>
        <Input
          id={id}
          type="password"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="API key for this server"
          autoComplete="off"
          spellCheck={false}
          data-1p-ignore
          data-lpignore="true"
          className="h-10 min-w-0 flex-1 font-mono placeholder:font-sans"
        />
        <Button type="submit" disabled={!draft.trim() || busy} className="h-10">
          Save key
        </Button>
        <Button type="button" variant="ghost" className="h-10" onClick={() => setEditing(false)}>
          Cancel
        </Button>
        <p className={`w-full text-xs ${server.encrypted ? "text-dust" : "text-[#FFD95A]"}`}>
          {server.encrypted
            ? "Saved in this computer's credential store and sent only to this server."
            : "This server is not on HTTPS, so the key will cross your network in plain text. Only save it on a network you trust."}
        </p>
      </form>
    );

  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-dust">
      <KeyRound className="size-3.5" aria-hidden />
      {server.key_configured ? (
        <>
          <span>
            API key <span className="font-mono text-starlight">{server.key_hint}</span>, in this computer&apos;s
            credential store
          </span>
          <Button variant="ghost" size="xs" onClick={() => setEditing(true)} disabled={busy}>
            Replace
          </Button>
          <Button
            variant="ghost"
            size="xs"
            className="hover:text-destructive"
            disabled={busy}
            onClick={() => void act(() => deleteLmKey(server.id), `${server.name} key removed`)}
          >
            Remove
          </Button>
        </>
      ) : (
        <>
          <span>No API key: only needed if this server requires one.</span>
          <Button variant="ghost" size="xs" onClick={() => setEditing(true)}>
            Add key
          </Button>
        </>
      )}
    </div>
  );
}
