// The request page: shows what is asked, seals the typed value in this browser, has the passkey
// approve it, and sends the sealed bytes. The value is read from the box once, sealed, and the box
// cleared; it isn't stored, logged, put in the URL or sent as it is. Errors are fixed messages.
import { b64url, challengeFor, MAX_FILE, sealFor, unb64 } from "./seal.js";

const $ = (id) => document.getElementById(id);
const parts = location.pathname.split("/").filter(Boolean);
// /secret/<id>, or /secret/link/<peer>/<id> for a request of a linked bridge (the page is the same; the peer checks the answer).
const linked = parts[1] === "link";
const id = linked ? parts[3] : parts[1];
const base = linked ? `/secret/link/${encodeURIComponent(parts[2])}/${encodeURIComponent(parts[3])}` : `/secret/${encodeURIComponent(parts[1])}`;
const say = (text, bad) => {
  $("status").textContent = text;
  $("status").className = bad ? "bad" : "";
};
const fact = (k, v, code) => {
  const dt = document.createElement("dt");
  dt.textContent = k;
  const dd = document.createElement("dd");
  const el = code ? document.createElement("code") : dd;
  el.textContent = v;
  if (code) dd.append(el);
  $("facts").append(dt, dd);
};

let req = null;
let tick = null;
const left = () => {
  const s = Math.max(0, Math.round((req.expires - Date.now()) / 1000));
  $("left").textContent = s > 0 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "lapsed";
  if (s === 0) {
    clearInterval(tick);
    $("form").hidden = true;
    say("This request has lapsed.", true);
  }
};

async function load() {
  let r;
  try {
    r = await fetch(`${base}/info`, { cache: "no-store" });
  } catch {
    return say("The bridge couldn't be reached.", true);
  }
  if (!r.ok) return say("This request isn't waiting: it was answered, has lapsed, or never existed.", true);
  req = await r.json();
  if (req.kind === "approve") return loadApprove();
  if (req.want === "file") $("value").required = false;
  $("title").textContent = `Provide ${req.label || req.name}`;
  fact("Name", req.name, true);
  fact("Reason", req.reason || "none given");
  fact("Worktree", req.worktree || "unknown");
  fact("Agent", req.agent || "unknown");
  fact("Machine", req.machine);
  if (linked) fact("Linked bridge", req.peer);
  fact("Key fingerprint", req.fingerprint, true);
  const dt = document.createElement("dt");
  dt.textContent = "Time left";
  const dd = document.createElement("dd");
  dd.id = "left";
  $("facts").append(dt, dd);
  fact("", "Check that the fingerprint matches the one in the terminal before sending.");
  if (!req.credentials.length) return linked && req.untrusted.length ? offerTrust() : say("No passkey is registered yet. Register one first.", true);
  $("value").required = req.want !== "file";
  $("form").hidden = false;
  tick = setInterval(left, 1000);
  left();
}

// A linked bridge trusts only passkeys its own phone approved: ask for one, and show the code the card there carries.
function offerTrust() {
  say("The other bridge doesn't trust a passkey of this one yet. Ask its phone to trust one.");
  $("trust").hidden = false;
  for (const p of req.untrusted) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = `Trust "${p.name}" there`;
    b.addEventListener("click", () => askTrust(p.credentialId, b));
    $("trust").append(b);
  }
}
async function askTrust(credentialId, button) {
  button.disabled = true;
  const once = async () => {
    const r = await fetch(`/secret/link/${encodeURIComponent(parts[2])}/trust`, { method: "POST", cache: "no-store", headers: { "content-type": "application/json" }, body: JSON.stringify({ credentialId }) });
    if (!r.ok) throw new Error("refused");
    return r.json();
  };
  try {
    for (let i = 0; i < 90; i++) {
      const a = await once();
      if (a.state === "trusted") return location.reload();
      if (a.state !== "waiting") throw new Error(a.state);
      say(a.match ? `Approve on the other bridge's phone only the card that shows ${a.match}.` : "Waiting for the other bridge's phone. Its card shows a code that doesn't match this passkey: don't approve it.");
      await new Promise((ok) => setTimeout(ok, 2000));
    }
    throw new Error("lapsed");
  } catch {
    say("The other bridge's phone didn't trust it. Nothing changed.", true);
    button.disabled = false;
  }
}

// An approval request (grove approve): the same facts, no value to type; a passkey says yes.
function loadApprove() {
  $("title").textContent = `Approve: ${req.what}`;
  if (req.detail) fact("Detail", req.detail);
  fact("Reason", req.reason || "none given");
  fact("Worktree", req.worktree || "unknown");
  fact("Agent", req.agent || "unknown");
  fact("Machine", req.machine);
  const dt = document.createElement("dt");
  dt.textContent = "Time left";
  const dd = document.createElement("dd");
  dd.id = "left";
  $("facts").append(dt, dd);
  if (!req.credentials.length) return say("No passkey is registered yet. Register one first.", true);
  $("approve").hidden = false;
  tick = setInterval(() => {
    left();
    if (Date.now() >= req.expires) $("approve").hidden = true;
  }, 1000);
  left();
}

$("approve").addEventListener("click", async () => {
  $("approve").disabled = true;
  try {
    say("Approve with your passkey...");
    const got = await navigator.credentials.get({
      publicKey: {
        challenge: unb64(req.challenge),
        rpId: location.hostname,
        allowCredentials: req.credentials.map((c) => ({ type: "public-key", id: unb64(c) })),
        userVerification: "required",
        timeout: 60000,
      },
    });
    const a = got.response;
    const res = await fetch(`/secret/${encodeURIComponent(id)}/approve`, {
      method: "POST",
      cache: "no-store",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        credentialId: b64url(new Uint8Array(got.rawId)),
        authenticatorData: b64url(new Uint8Array(a.authenticatorData)),
        clientDataJSON: b64url(new Uint8Array(a.clientDataJSON)),
        signature: b64url(new Uint8Array(a.signature)),
      }),
    });
    if (!res.ok) throw new Error("refused");
    clearInterval(tick);
    $("approve").hidden = true;
    say("Approved. The agent can go ahead.");
  } catch {
    say("That didn't go through. Nothing was approved.", true);
    $("approve").disabled = false;
  }
});

$("file").addEventListener("change", () => ($("value").required = !$("file").files.length && req?.want !== "file"));

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const box = $("value");
  const picked = $("file").files[0] ?? null;
  // Too big is said before it is read into memory, not after a passkey prompt and an upload.
  if (picked && picked.size > MAX_FILE) return say("That file is bigger than 5 MiB, the most a request takes. Nothing was handed over.", true);
  $("send").disabled = true;
  try {
    let sealed;
    let file = null;
    try {
      if (picked) {
        // A file: read into memory only, sealed as its raw bytes; its name is sent beside the ciphertext, signed with it.
        const bytes = new Uint8Array(await picked.arrayBuffer());
        file = { kind: "file", filename: picked.name.split(/[\\/]/).pop() };
        sealed = await sealFor(bytes, req);
      } else sealed = await sealFor(box.value, req);
    } finally {
      box.value = ""; // the plain value leaves the page here
      $("file").value = "";
    }
    const { challenge } = await challengeFor(req, sealed.ciphertext, file, sealed.seal);
    say("Approve with your passkey...");
    const got = await navigator.credentials.get({
      publicKey: {
        challenge: unb64(challenge),
        rpId: location.hostname,
        allowCredentials: req.credentials.map((c) => ({ type: "public-key", id: unb64(c) })),
        userVerification: "required",
        timeout: 60000,
      },
    });
    const a = got.response;
    const res = await fetch(`${base}/provide`, {
      method: "POST",
      cache: "no-store",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        credentialId: b64url(new Uint8Array(got.rawId)),
        ciphertext: sealed.ciphertext,
        ...(sealed.seal ? { seal: sealed.seal } : {}),
        ...(file ?? {}),
        authenticatorData: b64url(new Uint8Array(a.authenticatorData)),
        clientDataJSON: b64url(new Uint8Array(a.clientDataJSON)),
        signature: b64url(new Uint8Array(a.signature)),
      }),
    });
    if (res.status === 413 || res.status === 429) {
      // The bridge's own words for "too big" and "busy": no value in them.
      const why = await res.json().catch(() => ({}));
      say(typeof why.error === "string" ? why.error : "That didn't go through. Nothing was handed over. Try again.", true);
      $("send").disabled = false;
      return;
    }
    if (!res.ok) throw new Error("refused");
    clearInterval(tick);
    $("form").hidden = true;
    say("Sent. The command is running with the value.");
  } catch {
    // A fixed message: nothing of the value, the sealed bytes or the browser's own error text.
    say("That didn't go through. Nothing was handed over. Check the value and try again.", true);
    $("send").disabled = false;
  }
});

load();
