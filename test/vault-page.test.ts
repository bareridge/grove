// The two pages' own scripts (pair.js registers a passkey, vault.js is the vault page), run against a small stand-in for the
// browser: what they ask the authenticator for, when they ask the bridge again, and what they offer to click. Everything is made up.
import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import * as seal from "../bridge/secrets/page/vaultseal.js";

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

type Route = (path: string, init?: any) => { status?: number; body: any } | undefined | Promise<{ status?: number; body: any } | undefined>;
let puts: Record<string, any>;
let deleted: string[];
let held: Set<string>; // the copies in this browser's IndexedDB right now
const realSetTimeout = globalThis.setTimeout;

const install = (o: { copies?: string[]; state?: any; create?: (opts: any) => any; begin?: any; route?: Route; get?: (opts: any) => any } = {}) => {
  puts = {};
  deleted = [];
  held = new Set(o.copies ?? []);
  els = new Proxy({} as Record<string, El>, { get: (t, k: string) => (t[k] ??= new El()) });
  fetched = [];
  intervals = [];
  const g = globalThis as any;
  g.document = { getElementById: (id: string) => els[id], createElement: () => new El(), visibilityState: "visible", querySelectorAll: () => [] };
  g.window = { PublicKeyCredential: class {} };
  g.location = { hostname: "bridge.example", origin: "https://bridge.example" };
  g.navigator = { credentials: { create: async (opts: any) => o.create?.(opts), get: async (opts: any) => o.get?.(opts) } };
  g.setInterval = (f: () => void) => void intervals.push(f);
  g.fetch = async (path: string, init?: any) => {
    fetched.push(`${init?.method ?? "GET"} ${path}`);
    const routed = await o.route?.(path, init);
    if (routed) return { ok: (routed.status ?? 200) < 400, status: routed.status ?? 200, json: async () => routed.body };
    const json = path === "/secret/vault/state" ? o.state : path === "/secret/pair/begin" ? (o.begin ?? { challenge: "AAAA", user: "AAAA" }) : { ok: true };
    return { ok: true, status: 200, json: async () => json };
  };
  // IndexedDB with one store, "wrapped", whose keys are `copies`.
  g.indexedDB = {
    open: () => {
      const req: any = { result: { createObjectStore() {}, close() {}, transaction: () => ({ objectStore: () => ({ getAllKeys: () => ({ get result() { return [...held]; } }), delete: (k: string) => (deleted.push(k), held.delete(k), {}), put: (v: any, k: string) => ((puts[k] = v), held.add(k), {}) }), set oncomplete(f: () => void) { queueMicrotask(f); }, set onerror(_: any) {}, set onabort(_: any) {} }) } };
      queueMicrotask(() => req.onsuccess());
      return req;
    },
  };
};
const settle = (ms = 30) => new Promise((r) => realSetTimeout(r, ms));
/** Waits for `done()` (up to 10 s), so a slow machine only makes the test slower. */
const until = async (done: () => unknown) => {
  for (let i = 0; i < 1000 && !done(); i++) await settle(10);
  if (!done()) throw new Error("timed out waiting");
};
let n = 0;
const load = (file: string) => import(`../bridge/secrets/page/${file}?t=${n++}`);

beforeEach(() => void 0);
afterEach(() => {
  for (const k of ["document", "window", "location", "navigator", "setInterval", "setTimeout", "fetch", "indexedDB"]) (globalThis as any)[k] = saved[k];
});

describe("pair.js", () => {
  const register = async (begin?: any) => {
    let asked: any;
    install({ begin, create: (opts) => ((asked = opts), { rawId: new Uint8Array(16).buffer, response: { getPublicKey: () => new Uint8Array(4).buffer, getPublicKeyAlgorithm: () => -7, getAuthenticatorData: () => new Uint8Array(4).buffer, clientDataJSON: new Uint8Array(4).buffer } }) });
    await load("pair.js");
    els.code.value = "123456";
    await els.form.handlers.submit({ preventDefault() {} });
    expect(fetched).toContain("POST /secret/pair/finish");
    return asked.publicKey;
  };

  test("registers with PRF asked for when the bridge says the vault from a browser is on, so a security key that only offers it at creation can use it later", async () => {
    expect((await register({ challenge: "AAAA", user: "AAAA", prf: true })).extensions).toEqual({ prf: {} });
  });

  test("registers exactly as before when the bridge doesn't say so: no extension at all", async () => {
    expect(await register()).not.toHaveProperty("extensions");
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
    await until(() => els.passkeys.children.length);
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
    await until(() => els.passkeys.children.length);
    expect(els.pending.children.map((li) => li.children[0].textContent)).toEqual([expect.stringContaining("reveal B"), expect.stringContaining("read C")]);

    install({ copies: [], state: state(waiting) });
    await load("vault.js");
    await until(() => els.passkeys.children.length);
    expect(els.pending.children).toEqual([]);
  });

  describe("turning it on and off", () => {
    const BOX_KEY = "ZmFrZS11bnNlYWwta2V5LWZvci10ZXN0cy0xMjM0NTY=";
    const click = async (li: El, label: RegExp) => {
      await li.children.find((c) => c.handlers.click && label.test(c.textContent))!.handlers.click();
      await settle();
    };

    /** A bridge for the enrol steps: it answers the poll with a box sealed to whatever key the page asked for. */
    const enrolling = (confirmStatus: number) => {
      const seen: { recipient?: string; confirm?: any } = {};
      const route: Route = async (path, init) => {
        if (path === "/secret/vault/enroll/begin") return { body: { challenge: "AAAA" } };
        if (path === "/secret/vault/enroll") {
          seen.recipient = JSON.parse(init.body).recipient;
          // `match` is what the old bridge sent: this page must not show it.
          return { body: { id: "e1", expires: Date.now() + 60000, nonce: "n1", claim: "the-claim", match: "DEAD-BEEF-0000" } };
        }
        // The phone's side: the box is sealed to whatever key the page asked for.
        if (path === "/secret/vault/enroll/e1") return { body: seen.recipient ? { state: "ready", key: await seal.sealTo(new TextEncoder().encode(BOX_KEY), seen.recipient, "e1", "n1") } : { state: "waiting" } };
        if (path === "/secret/vault/enroll/e1/confirm") return ((seen.confirm = JSON.parse(init.body)), { status: confirmStatus, body: confirmStatus < 400 ? { ok: true } : { error: "no" } });
        // Like the real bridge: the passkey is listed as enabled only once the confirm has been accepted.
        if (path === "/secret/vault/state") return { body: { ...off, passkeys: [{ ...off.passkeys[0], vault: !!seen.confirm && confirmStatus < 400 }] } };
      };
      return { route, seen };
    };
    const assertion = () => ({ rawId: new Uint8Array(16).buffer, response: { authenticatorData: new Uint8Array(4).buffer, clientDataJSON: new Uint8Array(4).buffer, signature: new Uint8Array(4).buffer }, getClientExtensionResults: () => ({ prf: { results: { first: new Uint8Array(32).fill(7).buffer } } }) });
    const off = { installed: true, setup: true, passkeys: [{ credentialId: CRED, name: "Desk", vault: false }], pending: [] };

    const enable = async (confirmStatus: number) => {
      const e = enrolling(confirmStatus);
      install({ copies: [], state: off, route: e.route, get: assertion });
      (globalThis as any).setTimeout = (f: () => void) => realSetTimeout(f, 0);
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      await click(els.passkeys.children[0], /Use the vault/);
      // It ends with the bridge's confirm (and a deleted copy if that was refused).
      await until(() => e.seen.confirm);
      await settle();
      return e;
    };

    test("shows the code of its own key, never one from the bridge, and confirms only once its copy is saved", async () => {
      const e = await enable(200);
      expect(e.seen.recipient).toBeTruthy();
      expect(els.match.textContent).toBe(await seal.matchCode(e.seen.recipient!));
      expect(els.match.textContent).not.toBe("DEAD-BEEF-0000");
      expect(els.match.textContent).toMatch(/^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$/);
      expect(e.seen.confirm).toEqual({ claim: "the-claim" });
      expect(Object.keys(puts)).toEqual([CRED]);
      expect(deleted).toEqual([]);
    });

    test("the periodic refresh can't delete the copy that was just saved while the confirm is still on its way", async () => {
      const gate: { open?: () => void } = {};
      const waiting = new Promise<void>((r) => (gate.open = r));
      const e = enrolling(200);
      const confirm = e.route;
      let confirming = false;
      const route: Route = async (path, init) => {
        if (path.endsWith("/confirm")) {
          confirming = true;
          await waiting; // the bridge hasn't heard it yet: /state still says the passkey isn't enabled
        }
        return confirm(path, init);
      };
      install({ copies: [], state: off, route, get: assertion });
      (globalThis as any).setTimeout = (f: () => void) => realSetTimeout(f, 0);
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      const clicked = click(els.passkeys.children[0], /Use the vault/);
      await until(() => confirming);
      expect(held.has(CRED)).toBe(true);
      // The 5-second refresh fires now, and reads a /state that doesn't list the passkey as enabled yet.
      intervals[0]();
      await settle(100);
      expect(deleted).toEqual([]);
      expect(held.has(CRED)).toBe(true);
      gate.open!();
      await clicked;
      expect(deleted).toEqual([]);
      expect(held.has(CRED)).toBe(true);
    });

    test("another tab enabling a passkey (it holds the shared lock) keeps this tab's refresh from deleting the shared copy", async () => {
      // IndexedDB is shared by every tab, and this tab's own `working` count can't see the other tab's enabling.
      install({ copies: [CRED], state: off });
      let otherTabEnabling = true;
      const modes: string[] = [];
      (globalThis as any).navigator.locks = {
        request: async (_name: string, opts: any, fn: (lock: any) => any) => {
          modes.push(opts.mode);
          return opts.mode === "exclusive" && opts.ifAvailable && otherTabEnabling ? fn(null) : fn({});
        },
      };
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      expect(modes).toContain("exclusive");
      expect(deleted).toEqual([]);
      expect(held.has(CRED)).toBe(true);
      // Once nobody is enabling, the stale copy goes as before.
      otherTabEnabling = false;
      intervals[0]();
      await until(() => deleted.length);
      expect(deleted).toEqual([CRED]);
    });

    test("a state read before another tab finished enabling can't delete the copy it just confirmed: the deciding state is read inside the lock", async () => {
      let reads = 0;
      const route: Route = (path) => {
        if (path !== "/secret/vault/state") return undefined;
        // The first answer is old (the passkey not enabled yet); by the time the lock is free, the other tab's confirm has landed.
        return { body: { ...off, passkeys: [{ ...off.passkeys[0], vault: ++reads > 1 }] } };
      };
      install({ copies: [CRED], state: off, route });
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      await settle(100);
      expect(reads).toBeGreaterThan(1);
      expect(deleted).toEqual([]);
      expect(held.has(CRED)).toBe(true);
    });

    test("drops the copy again when the bridge doesn't confirm it", async () => {
      await enable(400);
      expect(deleted).toContain(CRED);
      expect(els.status.className).toBe("bad");
    });

    test("'Forget the copy in this browser' deletes only this browser's copy and leaves the passkey enabled for the others", async () => {
      install({ copies: [CRED], state: state([]) });
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      await click(els.passkeys.children[0], /Forget the copy in this browser/);
      expect(deleted).toEqual([CRED]);
      expect(fetched).not.toContain("POST /secret/vault/off");
    });

    test("switching off says so only when the bridge did it, and keeps this browser's copy when it didn't", async () => {
      install({ copies: [CRED], state: state([]), route: (path) => (path === "/secret/vault/off" ? { status: 500, body: { error: "no" } } : undefined) });
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      await click(els.passkeys.children[0], /off for this passkey everywhere/);
      expect(fetched).toContain("POST /secret/vault/off");
      expect(els.status.className).toBe("bad");
      expect(els.status.textContent).not.toMatch(/is off for this passkey/);
      expect(els.status.textContent).toMatch(/still on/);
      expect(deleted).toEqual([]);
    });

    test("a browser with no copy can switch the vault off for the passkey too", async () => {
      install({ copies: [], state: state([]) });
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      await click(els.passkeys.children[0], /off for this passkey everywhere/);
      expect(fetched).toContain("POST /secret/vault/off");
      expect(els.status.className).toBe("");
    });

    test("switching the vault off for the passkey is its own button, and says everywhere", async () => {
      install({ copies: [CRED], state: state([]) });
      await load("vault.js");
      await until(() => els.passkeys.children.length);
      await click(els.passkeys.children[0], /off for this passkey everywhere/);
      expect(fetched).toContain("POST /secret/vault/off");
      expect(deleted).toEqual([CRED]);
    });
  });
});
