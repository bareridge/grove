// The vault page: turns the vault on for a passkey in this browser (a copy of the unseal key from the phone, locked under
// the passkey's WebAuthn PRF output, kept in IndexedDB), and answers vault requests with that passkey. The unseal key and
// any value are held in this page's memory only while one request is made and are never sent as they are: only boxes sealed
// to the request's one-time key leave. Errors are fixed messages.
import { b64url, MAX_FILE, unb64 } from "./seal.js";
import { beginAnswer, challengeOf, enrollText, finishAnswer, matchCode, newBoxKey, openBox, PRF_SALT, unwrap, wrap } from "./vaultseal.js";

const $ = (id) => document.getElementById(id);
const say = (text, bad) => {
  $("status").textContent = text;
  $("status").className = bad ? "bad" : "";
};
const dec = new TextDecoder();
const UNSEAL_KEY = /^[A-Za-z0-9+/]{20,200}={0,2}$/;

// ---- the wrapped copies, in this browser only ------------------------------------------------------------------------
const db = () =>
  new Promise((ok, no) => {
    const r = indexedDB.open("grove-vault", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("wrapped");
    r.onsuccess = () => ok(r.result);
    r.onerror = () => no(r.error);
  });
const tx = async (mode, fn) => {
  const d = await db();
  try {
    return await new Promise((ok, no) => {
      const t = d.transaction("wrapped", mode);
      const req = fn(t.objectStore("wrapped"));
      t.oncomplete = () => ok(req?.result);
      t.onerror = t.onabort = () => no(t.error);
    });
  } finally {
    d.close();
  }
};
const saveCopy = (id, w) => tx("readwrite", (s) => s.put(w, id));
const loadCopy = (id) => tx("readonly", (s) => s.get(id));
const dropCopy = (id) => tx("readwrite", (s) => s.delete(id));
const copyIds = () => tx("readonly", (s) => s.getAllKeys());

const api = async (path, body) => {
  const r = await fetch(path, body === undefined ? { cache: "no-store" } : { method: "POST", cache: "no-store", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(j.error || "refused"), { say: r.status === 413 || r.status === 429 });
  return j;
};

/** One passkey prompt: the assertion for `challenge`, and the PRF result when `prf` says which credential and salt. */
async function assertion(challenge, credentials, prf) {
  const publicKey = {
    challenge: unb64(challenge),
    rpId: location.hostname,
    allowCredentials: credentials.map((c) => ({ type: "public-key", id: unb64(c) })),
    userVerification: "required",
    timeout: 60000,
  };
  if (prf) publicKey.extensions = { prf: { evalByCredential: Object.fromEntries(credentials.map((c) => [c, { first: PRF_SALT }])) } };
  const got = await navigator.credentials.get({ publicKey });
  const out = got.getClientExtensionResults?.().prf?.results?.first;
  const a = got.response;
  return {
    credentialId: b64url(new Uint8Array(got.rawId)),
    prf: out ? new Uint8Array(out) : null,
    proof: { authenticatorData: b64url(new Uint8Array(a.authenticatorData)), clientDataJSON: b64url(new Uint8Array(a.clientDataJSON)), signature: b64url(new Uint8Array(a.signature)) },
  };
}

// ---- turning it on for a passkey --------------------------------------------------------------------------------------
/**
 * Counts what is in flight and must not be undone by the page's own refresh (which deletes a copy the bridge doesn't list as
 * enabled): an enabling, from the passkey touch until the bridge has accepted the confirm, and an answer.
 */
let working = 0;
// IndexedDB is shared by every tab of this origin, so `working` alone can't protect another tab's fresh copy: an enabling
// also holds a shared Web Lock, and the cleanup deletes only when it can take the lock exclusively (nobody is enabling).
const LOCK = "grove-vault-enroll";
const exclusive = async (fn) => {
  working++;
  try {
    return navigator.locks?.request ? await navigator.locks.request(LOCK, { mode: "shared" }, fn) : await fn();
  } finally {
    working--;
  }
};
/** Runs `fn` only when no tab (this one included) is enabling a passkey; without Web Locks, only this tab's own count is known. */
const whenIdle = async (fn) => {
  if (!navigator.locks?.request) return working ? undefined : fn();
  return navigator.locks.request(LOCK, { mode: "exclusive", ifAvailable: true }, (lock) => (lock && !working ? fn() : undefined));
};

async function enable(p) {
  await exclusive(() => enableOnce(p));
  await load();
}

async function enableOnce(p) {
  try {
    say("Touch your passkey...");
    const mine = await newBoxKey();
    const { challenge } = await api("/secret/vault/enroll/begin", { credentialId: p.credentialId });
    const got = await assertion(await challengeOf(enrollText(p.credentialId, challenge, mine.publicKey, mine.kem?.publicKey)), [p.credentialId], true);
    // Nothing has been asked of the bridge or the phone yet: a passkey without PRF stops here, as before.
    if (!got.prf || got.prf.byteLength !== 32) return say("This passkey or browser can't do PRF, so the vault stays on the phone. (A security key registered before Grove asked for PRF has to be registered again.)", true);
    const ask = await api("/secret/vault/enroll", { credentialId: p.credentialId, recipient: mine.publicKey, ...(mine.kem ? { recipient2: mine.kem.publicKey } : {}), ...got.proof });
    // The code comes from this page's own key, never from the bridge: the phone derives it from the key it was asked to seal to.
    $("match").textContent = await matchCode(mine.publicKey);
    $("matchbox").hidden = false;
    say("Approve on your phone...");
    for (;;) {
      if (Date.now() > ask.expires) throw new Error("expired");
      await new Promise((r) => setTimeout(r, 1500));
      const s = await api(`/secret/vault/enroll/${encodeURIComponent(ask.id)}`);
      if (s.state === "ready") {
        const key = dec.decode(await openBox(s.key, mine, ask.id, ask.nonce, s.seal));
        if (!UNSEAL_KEY.test(key)) throw new Error("key");
        await saveCopy(p.credentialId, await wrap(key, got.prf, p.credentialId, location.origin));
        // The bridge enables the passkey only on this: a copy it never heard about is dropped again.
        try {
          await api(`/secret/vault/enroll/${encodeURIComponent(ask.id)}/confirm`, { claim: ask.claim });
        } catch (err) {
          await dropCopy(p.credentialId).catch(() => {});
          throw err;
        }
        break;
      }
      if (s.state !== "waiting") throw new Error(s.state);
    }
    $("matchbox").hidden = true;
    say("The vault is on for this passkey in this browser.");
  } catch {
    $("matchbox").hidden = true;
    say("That didn't go through. Nothing was enabled.", true);
  }
}

/** Deletes this browser's copy only. The passkey stays enabled on the bridge, so another browser with a copy keeps working. */
async function forget(p) {
  await dropCopy(p.credentialId).catch(() => {});
  say("This browser no longer holds a copy of the vault key.");
  await load();
}

/** Switches the passkey's vault off on the bridge for every browser (each one's copy is deleted the next time its page loads). */
async function switchOff(p) {
  try {
    await api("/secret/vault/off", { credentialId: p.credentialId });
  } catch {
    // Not done: it is still on for the bridge, and this browser keeps its copy.
    say("That didn't go through. The vault is still on for this passkey.", true);
    return load();
  }
  await dropCopy(p.credentialId).catch(() => {});
  say("The vault is off for this passkey, in every browser.");
  await load();
}

// ---- answering a vault request ---------------------------------------------------------------------------------------
/** Unseals request `id` with the passkey: `value` for a store. Returns the bridge's answer (a reveal's value opened, a list's names). */
async function answer(id, value, file) {
  return exclusive(() => answerOnce(id, value, file));
}
async function answerOnce(id, value, file) {
  const req = await api(`/secret/${encodeURIComponent(id)}/info`);
  const mine = (await copyIds()).filter((c) => req.credentials.includes(c));
  if (!mine.length) throw new Error("no copy");
  const step = await beginAnswer(req);
  const got = await assertion(step.challenge, mine, true);
  if (!got.prf) throw new Error("prf");
  let unsealKey = await unwrap(await loadCopy(got.credentialId), got.prf, got.credentialId, location.origin);
  const parts = await finishAnswer(req, step, unsealKey, value, file);
  unsealKey = "";
  const res = await api(`/secret/${encodeURIComponent(id)}/unseal`, { credentialId: got.credentialId, ...parts, ...got.proof });
  if (!res.ok) throw new Error(res.error || "refused");
  if (res.value && step.back) {
    const opened = await openBox(res.value, step.back, req.id, req.nonce, res.seal);
    res.value = res.kind === "file" ? opened : dec.decode(opened); // a file stays bytes
  }
  return res;
}

let shownTimer = null;
const show = (text) => {
  $("shown").textContent = text;
  clearTimeout(shownTimer);
  shownTimer = setTimeout(() => ($("shown").textContent = ""), 30000);
};

// A revealed file is offered as a download made in this page, and its address is dropped with the text after 30 seconds.
const showFile = (bytes, filename) => {
  const url = URL.createObjectURL(new Blob([bytes]));
  const a = document.createElement("a");
  a.href = url;
  a.download = String(filename || "file").split(/[\\/]/).pop();
  a.textContent = `Save ${a.download} (${bytes.length} bytes)`;
  $("shown").replaceChildren(a);
  clearTimeout(shownTimer);
  shownTimer = setTimeout(() => (URL.revokeObjectURL(url), $("shown").replaceChildren()), 30000);
};

async function run(op, name, value, file) {
  try {
    say("Touch your passkey...");
    const r = await api("/secret/vault/request", { op, ...(name ? { name } : {}) });
    const res = await answer(r.id, value, file);
    if (op === "reveal" && res.kind === "file") showFile(res.value, res.filename);
    else if (op === "reveal") show(res.value);
    else if (op === "list") show(res.names.length ? res.names.join(", ") : "Nothing is remembered yet.");
    say(op === "store" ? `Remembered ${name}.` : op === "forget" ? `Forgot ${name}.` : "Done.");
  } catch (e) {
    // The bridge's own words for "too big" and "busy" (no value in them); anything else stays one fixed line.
    say(e?.say ? e.message : e?.message === "size" ? "That is bigger than the vault takes (a file up to 5 MiB, a text up to 4096 bytes). Nothing was changed." : "That didn't go through. Nothing was changed.", true);
  }
  await load();
}

$("file").addEventListener("change", () => ($("value").required = !$("file").files.length));
$("store").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("name").value.trim();
  const picked = $("file").files[0] ?? null;
  let value = $("value").value;
  let file;
  if (picked) {
    // Too big is said before it is read into memory, not after a passkey prompt and an upload.
    if (picked.size > MAX_FILE) return say("That file is bigger than 5 MiB, the most the vault remembers. Nothing was changed.", true);
    // A file: read into memory only, sealed as its raw bytes, its name signed with it.
    value = new Uint8Array(await picked.arrayBuffer());
    file = { filename: picked.name.split(/[\\/]/).pop() };
  }
  $("value").value = ""; // the plain value leaves the box here
  $("file").value = "";
  await run("store", name, value, file);
});
for (const b of document.querySelectorAll("[data-op]")) b.addEventListener("click", () => run(b.dataset.op, $("who").value.trim()));

// ---- the page ---------------------------------------------------------------------------------------------------------
const button = (label, fn) => {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.addEventListener("click", fn);
  return b;
};

async function load() {
  let st;
  try {
    st = await api("/secret/vault/state");
  } catch {
    return say("The vault isn't turned on on this bridge.", true);
  }
  // A copy for a passkey the bridge no longer has enabled (removed, or switched off) is deleted here.
  const have = new Set(await copyIds().catch(() => []));
  // Not while one is being enabled, here or in another tab: its copy is saved before the bridge has been told, so /state can't list it yet.
  // The state that decides a deletion is read inside the lock: the one above may be older than an enabling another tab just finished.
  await whenIdle(async () => {
    if (![...have].some((id) => !st.passkeys.some((p) => p.credentialId === id && p.vault))) return;
    let fresh;
    try {
      fresh = await api("/secret/vault/state");
    } catch {
      return;
    }
    for (const id of have) if (!fresh.passkeys.some((p) => p.credentialId === id && p.vault)) (await dropCopy(id).catch(() => {}), have.delete(id));
  });
  const list = $("passkeys");
  list.replaceChildren();
  if (!st.passkeys.length) list.append(Object.assign(document.createElement("li"), { textContent: "No passkey is registered yet." }));
  for (const p of st.passkeys) {
    const li = document.createElement("li");
    li.append(`${p.name} `);
    if (have.has(p.credentialId)) li.append("(on here) ", button("Forget the copy in this browser", () => forget(p)), button("Switch the vault off for this passkey everywhere", () => switchOff(p)));
    else {
      li.append(button(p.vault ? "Use the vault from this browser too" : "Use the vault from this browser", () => enable(p)));
      // A browser with no copy may switch it off for everyone too (a lost device's copy is cleared the same way).
      if (p.vault) li.append(button("Switch the vault off for this passkey everywhere", () => switchOff(p)));
    }
    list.append(li);
  }
  if (!st.installed || !st.setup) say(st.installed ? "The vault isn't set up yet: set it up from the phone first." : "The vault isn't installed on this machine.", true);
  $("use").hidden = !have.size || !st.setup;
  const pending = $("pending");
  pending.replaceChildren();
  // Only what a click here can finish: with a copy of the key in this browser, and never a store (its value is typed above).
  for (const r of have.size ? st.pending.filter((x) => x.op !== "store") : []) {
    const li = document.createElement("li");
    li.append(`${r.agent || "An agent"} wants to ${r.op}${r.name ? ` ${r.name}` : ""}${r.worktree ? ` (${r.worktree})` : ""} `);
    li.append(button("Unseal with passkey", async () => {
      try {
        say("Touch your passkey...");
        const res = await answer(r.id);
        if (r.op === "reveal") show(res.value);
        else if (r.op === "list") show(res.names.length ? res.names.join(", ") : "Nothing is remembered yet.");
        say("Done.");
      } catch {
        say("That didn't go through. Nothing was changed.", true);
      }
      await load();
    }));
    pending.append(li);
  }
}

if (!window.PublicKeyCredential || !navigator.credentials) say("This browser has no passkeys.", true);
else {
  load();
  // A request an agent opens while the page sits open shows up without a reload.
  setInterval(() => document.visibilityState === "visible" && !working && load(), 5000);
}
