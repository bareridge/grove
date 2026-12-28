// Every herdr the bridge reads. Its own herdr always; and, for each grove whose
// workspaces live in a herdr of its own (WSL's grove on a Windows PC: GM_GROVES' `herdr`),
// that herdr too, reached through a relay (relay.ts). Two herdr servers number their
// workspaces and panes independently (both can have a "w8:p1"), so a pane of a grove's own
// herdr is known by its key, "<grove>/<pane id>" (its workspace and tab ids likewise),
// and every ask about a pane goes to the herdr its key names. The bridge's own herdr keeps
// plain ids, so with one herdr nothing changes. herdr's ids never contain "/".
import type { AccountFolders } from "./chat/accounts";
import { agyRoots } from "./chat/agy";
import { agyTopSession } from "./chat/agyparent";
import { HerdrClient } from "./herdr";
import { Relay, wslRelayCommand, type RelayInfo } from "./relay";
import { byUrgency, SessionState, type HerdrStatus, type PaneView, type SessionView } from "./state";
import type { GroveSpec } from "./groves";

/** A herdr id as the app knows it: as is on the bridge's own herdr, "<host>/<id>" on another. */
export const scopedId = (host: string, id: string) => (host ? `${host}/${id}` : id);

/** The herdr a key names, and the id that herdr knows it by. */
export function unscope(key: string): { host: string; id: string } {
  const i = key.indexOf("/");
  return i < 0 ? { host: "", id: key } : { host: key.slice(0, i), id: key.slice(i + 1) };
}

export interface HerdrHost {
  /** "" for the bridge's own herdr, else the grove whose own herdr it is. */
  id: string;
  /** The grove its panes belong to, for their badge ("" when it isn't one grove's). */
  grove: string;
  client: HerdrClient;
  state: SessionState;
  /** Set for a herdr reached through a relay. */
  relay?: Relay;
  /** The environment its agents' transcripts are found with (HOME), or null while not known yet. */
  transcriptEnv(): Record<string, string | undefined> | null;
}

export interface HerdrsOptions {
  /** The bridge's own herdr. */
  socketPath: string;
  specs: GroveSpec[];
  /** The environment the bridge's own agents' transcripts are found with. */
  env: Record<string, string | undefined>;
  /** The relay command for a grove with its own herdr (tests give their own); default wsl-relay.py in its distro. */
  relayFor?: (spec: GroveSpec) => string[];
  pollMs?: number;
  platform?: string;
  /** The account folders of a herdr's agents (chat/accounts.ts). */
  accounts?: (host: HerdrHost) => Promise<AccountFolders>;
}

/**
 * Where WSL's home folder is from Windows: \\wsl.localhost\<distro>\home\me. The chat view
 * reads a WSL agent's transcript from there, read-only, as it reads a Windows one.
 */
export function wslHome(info: RelayInfo, platform: string = process.platform) {
  if (platform !== "win32" || !info.distro || !info.home) return info.home;
  return `\\\\wsl.localhost\\${info.distro}${info.home.replace(/\//g, "\\")}`;
}

export class Herdrs {
  readonly hosts: HerdrHost[];
  view: SessionView = { connected: false, panes: [] };
  private listeners = new Set<(v: SessionView) => void>();
  private lastJson = "";

  constructor(o: HerdrsOptions) {
    const own = new HerdrClient(o.socketPath);
    const shared = o.specs.filter((s) => s.herdr === "bridge");
    this.hosts = [
      {
        id: "",
        // With more than one grove, the bridge's herdr's panes are that grove's when only one grove uses it.
        grove: o.specs.length > 1 && shared.length === 1 ? shared[0].id : "",
        client: own,
        state: new SessionState(own, o.pollMs),
        transcriptEnv: () => o.env,
      },
    ];
    for (const spec of o.specs.filter((s) => s.herdr === "wsl")) {
      const relay = new Relay(o.relayFor ? o.relayFor(spec) : wslRelayCommand(spec.wsl || undefined));
      const client = new HerdrClient(relay.dial);
      this.hosts.push({
        id: spec.id,
        grove: spec.id,
        client,
        state: new SessionState(client, o.pollMs),
        relay,
        transcriptEnv: () => (relay.info ? { HOME: wslHome(relay.info, o.platform) } : null),
      });
    }
    for (const h of this.hosts) {
      h.state.prepare = async (view) => {
        const env = h.transcriptEnv();
        if (!env) return;
        for (const p of view.panes) {
          if (p.agent_id?.toLowerCase() !== "agy" || !p.session) continue;
          p.session = await agyTopSession(p.session, agyRoots(env), async () => (await o.accounts?.(h))?.agy ?? []);
        }
      };
      h.state.onChange(() => this.publish());
    }
  }

  get own() {
    return this.hosts[0];
  }

  onChange(fn: (v: SessionView) => void) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  start() {
    return Promise.all(this.hosts.map((h) => h.state.start())).then(() => {});
  }

  refresh() {
    return Promise.all(this.hosts.map((h) => h.state.refresh())).then(() => {});
  }

  stop() {
    for (const h of this.hosts) {
      h.state.stop();
      h.relay?.stop();
    }
  }

  /** The pids of a pane's shell and of what runs in front of it, on this machine; [] for another machine's herdr or when herdr can't say. */
  async panePids(paneKey: string): Promise<number[]> {
    const r = this.resolve(paneKey);
    if (!r || r.host.id !== "") return [];
    try {
      const info = (await r.host.client.request<any>("pane.process_info", { pane_id: r.id }))?.process_info;
      const pids = [info?.shell_pid, ...(Array.isArray(info?.foreground_processes) ? info.foreground_processes.map((x: any) => x?.pid) : [])];
      return pids.filter((x): x is number => Number.isInteger(x) && x > 0);
    } catch {
      return [];
    }
  }

  /** The host a pane, workspace or tab key belongs to, and the id its herdr knows. */
  resolve(key: string): { host: HerdrHost; id: string } | null {
    const { host, id } = unscope(key);
    const h = this.hosts.find((x) => x.id === host);
    return h ? { host: h, id } : null;
  }

  /** A pane of the merged view, with its herdr and the id that herdr knows it by. */
  pane(key: string): { host: HerdrHost; id: string; pane: PaneView } | null {
    const pane = this.view.panes.find((p) => p.pane_id === key) ?? this.hidden().find((p) => p.pane_id === key);
    const r = pane && this.resolve(key);
    return r ? { ...r, pane } : null;
  }

  /** The helpers' agents the view leaves out, under the same keys as its panes. */
  private hidden(): PaneView[] {
    return this.hosts.flatMap((h) => (!h.id ? h.state.hidden : h.state.view.connected ? h.state.hidden.map((p) => this.keyed(h, p)) : []));
  }

  private keyed(h: HerdrHost, p: PaneView): PaneView {
    return {
      ...p,
      pane_id: scopedId(h.id, p.pane_id),
      workspace_id: scopedId(h.id, p.workspace_id),
      tab_id: scopedId(h.id, p.tab_id),
      herdr: h.id,
      ...(h.grove ? { grove: h.grove } : {}),
    };
  }

  /** Why a grove's own herdr can't be reached right now, "" when it can or has none. */
  errorOf(grove: string): string {
    const h = this.hosts.find((x) => x.id && x.id === grove);
    if (!h || h.state.view.connected) return "";
    return h.state.view.error || h.relay?.error || "";
  }

  /** The bridge's own herdr's view, with every other herdr's panes added under their keys. */
  merge(): SessionView {
    const own = this.own.state.view;
    if (this.hosts.length === 1 && !this.own.grove) return own;
    const panes = this.hosts.flatMap((h) =>
      // A herdr that went away takes its panes with it (the bridge's own keeps its last list, as before).
      h.id && !h.state.view.connected
        ? []
        : h.state.view.panes.map((p) => this.keyed(h, p)),
    );
    panes.sort(byUrgency);
    const herdrs: HerdrStatus[] = this.hosts.map((h) => {
      const v = h.state.view;
      const s: HerdrStatus = { id: h.id, grove: h.grove, connected: v.connected };
      if (v.error) s.error = v.error;
      if (v.version) s.version = v.version;
      return s;
    });
    return { ...own, panes, herdrs };
  }

  private publish() {
    const v = this.merge();
    const hidden = this.hidden();
    const json = JSON.stringify(v) + (hidden.length ? JSON.stringify(hidden) : "");
    if (json === this.lastJson) return;
    this.lastJson = json;
    this.view = v;
    for (const fn of this.listeners) fn(v);
  }
}
