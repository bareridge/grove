// The two pages' own scripts (pair.js registers a passkey, vault.js is the vault page), run against a small stand-in for the
// browser: what they ask the authenticator for, when they ask the bridge again, and what they offer to click. Everything is made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";

class El {
  textContent = "";
  className = "";
  value = "";
  hidden = false;
  disabled = false;
  type = "";
  dataset: Record<string, string> = {};
  children: El[] = [];
  handlers: Record<string, (e?: any) => any> = {};
  addEventListener(t: string, f: (e?: any) => any) {
    this.handlers[t] = f;
  }
  append(...xs: (El | string)[]) {
    for (const x of xs) this.children.push(typeof x === "string" ? Object.assign(new El(), { textContent: x }) : x);
  }
  replaceChildren(...xs: El[]) {
    this.children = [...xs];
  }
}

const CRED = "AAAAAAAAAAAAAAAAAAAAAA";
const saved = { ...globalThis } as any;
let els: Record<string, El>;
let fetched: string[];
let intervals: (() => void)[];

const install = (o: { copies?: string[]; state?: any; create?: (opts: any) => any } = {}) => {
  els = new Proxy({} as Record<string, El>, { get: (t, k: string) => (t[k] ??= new El()) });
  fetched = [];
  intervals = [];
  const g = globalThis as any;
  g.document = { getElementById: (id: string) => els[id], createElement: () => new El(), visibilityState: "visible", querySelectorAll: () => [] };
  g.window = { PublicKeyCredential: class {} };
  g.location = { hostname: "bridge.example", origin: "https://bridge.example" };
  g.navigator = { credentials: { create: async (opts: any) => o.create?.(opts) } };
  g.setInterval = (f: () => void) => void intervals.push(f);
  g.fetch = async (path: string, init?: any) => {
    fetched.push(`${init?.method ?? "GET"} ${path}`);
    const json = path === "/secret/vault/state" ? o.state : path === "/secret/pair/begin" ? { challenge: "AAAA", user: "AAAA" } : { ok: true };
    return { ok: true, status: 200, json: async () => json };
  };
  // IndexedDB with one store, "wrapped", whose keys are `copies`.
  g.indexedDB = {
    open: () => {
      const req: any = { result: { createObjectStore() {}, close() {}, transaction: () => ({ objectStore: () => ({ getAllKeys: () => ({ get result() { return o.copies ?? []; } }), delete: () => ({}) }), set oncomplete(f: () => void) { queueMicrotask(f); }, set onerror(_: any) {}, set onabort(_: any) {} }) } };
      queueMicrotask(() => req.onsuccess());
      return req;
    },
  };
};
const settle = () => new Promise((r) => setTimeout(r, 30));
let n = 0;
const load = (file: string) => import(`../bridge/secrets/page/${file}?t=${n++}`);

beforeEach(() => void 0);
afterEach(() => {
  for (const k of ["document", "window", "location", "navigator", "setInterval", "fetch", "indexedDB"]) (globalThis as any)[k] = saved[k];
});

describe("pair.js", () => {
  test("registers a passkey with PRF asked for, so a security key that only offers it at creation can use the vault later", async () => {
    let asked: any;
    install({ create: (opts) => ((asked = opts), { rawId: new Uint8Array(16).buffer, response: { getPublicKey: () => new Uint8Array(4).buffer, getPublicKeyAlgorithm: () => -7, getAuthenticatorData: () => new Uint8Array(4).buffer, clientDataJSON: new Uint8Array(4).buffer } }) });
    await load("pair.js");
    els.code.value = "123456";
    await els.form.handlers.submit({ preventDefault() {} });
    expect(asked.publicKey.extensions).toEqual({ prf: {} });
    expect(fetched).toContain("POST /secret/pair/finish");
  });
});

describe("vault.js", () => {
  const state = (pending: any[]) => ({ installed: true, setup: true, passkeys: [{ credentialId: CRED, name: "Desk", vault: true }], pending });
  const waiting = [
    { id: "r1", op: "store", name: "A", worktree: "w", agent: "claude" },
    { id: "r2", op: "reveal", name: "B", worktree: "w", agent: "claude" },
    { id: "r3", op: "read", name: "C", worktree: "w", agent: "claude" },
  ];

  test("looks again for waiting requests while it sits open, but not while the tab is hidden", async () => {
    install({ copies: [CRED], state: state([]) });
    await load("vault.js");
    await settle();
    const first = fetched.filter((f) => f === "GET /secret/vault/state").length;
    expect(first).toBe(1);
    expect(intervals.length).toBe(1);
    intervals[0]();
    await settle();
    expect(fetched.filter((f) => f === "GET /secret/vault/state").length).toBe(2);
    (globalThis as any).document.visibilityState = "hidden";
    intervals[0]();
    await settle();
    expect(fetched.filter((f) => f === "GET /secret/vault/state").length).toBe(2);
  });

  test("offers only what a click can complete: never a store, and nothing when this browser holds no copy", async () => {
    install({ copies: [CRED], state: state(waiting) });
    await load("vault.js");
    await settle();
    expect(els.pending.children.map((li) => li.children[0].textContent)).toEqual([expect.stringContaining("reveal B"), expect.stringContaining("read C")]);

    install({ copies: [], state: state(waiting) });
    await load("vault.js");
    await settle();
    expect(els.pending.children).toEqual([]);
  });
});
