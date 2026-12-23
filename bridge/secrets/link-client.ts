// One passkey for linked machines, the side whose page the person uses (the local bridge, L).
//
// GM_SECRETS_LINKS names the peers whose typed-input requests this bridge also shows a page for. L keeps one
// WebSocket to each, as any client connects (through `tailscale serve`, as this machine's login, so the
// peer's GM_ALLOW_USERS applies), and asks to watch its waiting requests. The peer must also list this
// bridge's origin in its own GM_SECRETS_TRUST, or it refuses everything here.
//
// L serves the page and forwards the sealed bytes and the assertion untouched. It decides nothing: the peer
// checks the assertion itself (bridge/secrets/link.ts).
import { createHash } from "node:crypto";

/** A peer's WebSocket address from what a user wrote: wss://host[:port]/ws, an https:// address or a bare host[:port], or ws:// on loopback for a test. */
export function linkUrl(raw: string): string | null {
  const s = raw.trim();
  if (!s) return null;
  try {
    if (/^wss?:\/\//i.test(s)) {
      const u = new URL(s);
      if (u.protocol === "ws:" && !["127.0.0.1", "localhost", "[::1]"].includes(u.hostname)) return null;
      if (u.pathname === "/" || u.pathname === "") u.pathname = "/ws";
      return u.href;
    }
    if (s.includes("://") && !/^https:\/\//i.test(s)) return null;
    const u = new URL(/^https:\/\//i.test(s) ? s : `https://${s}`);
    if (u.protocol !== "https:" || u.username || u.password) return null;
    return `wss://${u.host}/ws`;
  } catch {
    return null;
  }
}

/** GM_SECRETS_LINKS: comma-separated peers. What isn't one is listed under `bad`. */
export function linkTargets(raw: string | undefined): { urls: string[]; bad: string[] } {
  const urls: string[] = [];
  const bad: string[] = [];
  for (const part of (raw ?? "").split(",").map((x) => x.trim()).filter(Boolean)) {
    const u = linkUrl(part);
    if (u) {
      if (!urls.includes(u)) urls.push(u);
    } else bad.push(part);
  }
  return { urls, bad };
}

/** What the peer says of a waiting typed-input request (no value exists at this point). */
export interface PeerRequest {
  id: string;
  name: string;
  label: string;
  reason: string;
  worktree: string;
  agent: string;
  machine: string;
  pubkey: string;
  pubkey2?: string;
  fingerprint: string;
  nonce: string;
  expires: number;
}

export interface PeerReply {
  t: string;
  id?: string;
  message?: string;
  state?: string;
  match?: string;
  expires?: number;
  error?: string;
}

/** One linked peer. */
export class LinkPeer {
  requests: PeerRequest[] = [];
  /** The credential ids the peer's phone approved for this bridge's origin. */
  credentials: string[] = [];
  connected = false;
  /** The origin this bridge announced to the peer; every page of this peer must be opened at it. */
  origin: string | null = null;
  private ws: WebSocket | null = null;
  private wait = new Map<string, (m: PeerReply) => void>();
  private n = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stopped = false;
  private backoff = 1000;

  constructor(
    readonly url: string,
    private o: { origin: () => Promise<string | null>; log: (line: string) => void; WS?: typeof WebSocket; maxBackoffMs?: number; timeoutMs?: number },
  ) {}

  /** What a page's address names this peer by: a short hash of its address, not the address. */
  get key(): string {
    return createHash("sha256").update(this.url).digest("hex").slice(0, 8);
  }
  get host(): string {
    try {
      return new URL(this.url).host;
    } catch {
      return "peer";
    }
  }

  start() {
    this.stopped = false;
    void this.connect();
  }
  stop() {
    this.stopped = true;
    if (this.timer) clearTimeout(this.timer);
    try {
      this.ws?.close();
    } catch {}
    this.ws = null;
    this.connected = false;
    this.fail("closed");
  }

  private fail(why: string) {
    for (const [id, r] of this.wait) r({ t: "error", id, message: why });
    this.wait.clear();
  }

  private retry() {
    if (this.stopped) return;
    this.connected = false;
    this.requests = [];
    this.credentials = [];
    this.fail("The link to that bridge is down.");
    const ms = this.backoff;
    this.backoff = Math.min(this.backoff * 2, this.o.maxBackoffMs ?? 30000);
    this.timer = setTimeout(() => void this.connect(), ms);
  }

  private async connect() {
    if (this.stopped) return;
    let origin: string | null = null;
    try {
      origin = await this.o.origin();
    } catch {}
    // Stopped while the address was being looked up: don't open a connection after shutdown.
    if (this.stopped) return;
    if (!origin) {
      this.o.log("secrets: a linked peer needs this bridge's own address (GM_PUBLIC_URL or tailscale serve); will try again");
      return this.retry();
    }
    this.origin = origin;
    let ws: WebSocket;
    try {
      ws = new (this.o.WS ?? WebSocket)(this.url);
    } catch {
      return this.retry();
    }
    this.ws = ws;
    ws.onerror = () => {};
    ws.onclose = () => {
      if (this.ws === ws) this.retry();
    };
    ws.onmessage = (e) => {
      let m: any;
      try {
        m = JSON.parse(String(e.data));
      } catch {
        return;
      }
      if (m?.t === "bridge") {
        if (!Array.isArray(m.bridge?.extensions) || !m.bridge.extensions.includes("secrets")) {
          this.o.log("secrets: a linked peer has no secrets extension");
          return;
        }
        void this.ask("secrets.link.watch", { origin }).then((r) => {
          if (r.t === "ok") {
            this.connected = true;
            this.backoff = 1000;
          } else this.o.log(`secrets: a linked peer refused the link: ${String(r.message ?? "").slice(0, 100)}`);
        });
      } else if (m?.t === "secrets.link.pending") {
        this.requests = Array.isArray(m.requests) ? m.requests.filter((r: any) => r && typeof r.id === "string").slice(0, 50) : [];
        this.credentials = Array.isArray(m.credentials) ? m.credentials.filter((c: unknown) => typeof c === "string") : [];
      } else if (typeof m?.id === "string" && this.wait.has(m.id)) {
        const r = this.wait.get(m.id)!;
        this.wait.delete(m.id);
        r(m);
      }
    };
  }

  /** Sends one message to the peer, as a client does (`id` first: it isn't one this bridge sends its own clients), and waits for its answer (`ok`, `error` or the message's own reply). Never throws: a failure is an `error` reply. */
  ask(t: string, fields: Record<string, unknown>, slowMs?: number): Promise<PeerReply> {
    return new Promise((resolve) => {
      const ws = this.ws;
      if (!ws || ws.readyState !== 1) return resolve({ t: "error", message: "The link to that bridge is down." });
      const id = `l${++this.n}`;
      const timer = setTimeout(() => {
        this.wait.delete(id);
        resolve({ t: "error", id, message: "That bridge didn't answer." });
      }, this.o.timeoutMs ?? slowMs ?? 10000);
      this.wait.set(id, (m) => (clearTimeout(timer), resolve(m)));
      try {
        ws.send(JSON.stringify({ id, t, ...fields }));
      } catch {
        this.wait.delete(id);
        clearTimeout(timer);
        resolve({ t: "error", id, message: "The link to that bridge is down." });
      }
    });
  }

  /** A waiting request of the peer's (null once answered, lapsed or unknown: the peer is the one that knows, and tells us when it changes). */
  request(id: unknown): PeerRequest | null {
    return this.connected && typeof id === "string" ? (this.requests.find((r) => r.id === id) ?? null) : null;
  }
}

/** The peers this bridge shows pages for. */
export class LinkClient {
  readonly peers: LinkPeer[];
  constructor(urls: string[], o: { origin: () => Promise<string | null>; log: (line: string) => void; WS?: typeof WebSocket; maxBackoffMs?: number; timeoutMs?: number }) {
    this.peers = urls.map((u) => new LinkPeer(u, o));
  }
  start() {
    for (const p of this.peers) p.start();
  }
  stop() {
    for (const p of this.peers) p.stop();
  }
  peer(key: unknown): LinkPeer | undefined {
    return typeof key === "string" ? this.peers.find((p) => p.key === key) : undefined;
  }
}
