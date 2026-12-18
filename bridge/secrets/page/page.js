// The request page: shows what is asked, seals the typed value in this browser, has the passkey
// approve it, and sends the sealed bytes. The value is read from the box once, sealed, and the box
// cleared; it isn't stored, logged, put in the URL or sent as it is. Errors are fixed messages.
import { b64url, challengeFor, seal, unb64 } from "./seal.js";

const $ = (id) => document.getElementById(id);
const id = location.pathname.split("/").filter(Boolean)[1];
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
    r = await fetch(`/secret/${encodeURIComponent(id)}/info`, { cache: "no-store" });
  } catch {
    return say("The bridge couldn't be reached.", true);
  }
  if (!r.ok) return say("This request isn't waiting: it was answered, has lapsed, or never existed.", true);
  req = await r.json();
  if (req.kind === "approve") return loadApprove();
  $("title").textContent = `Provide ${req.label || req.name}`;
  fact("Name", req.name, true);
  fact("Reason", req.reason || "none given");
  fact("Worktree", req.worktree || "unknown");
  fact("Agent", req.agent || "unknown");
  fact("Machine", req.machine);
  fact("Key fingerprint", req.fingerprint, true);
  const dt = document.createElement("dt");
  dt.textContent = "Time left";
  const dd = document.createElement("dd");
  dd.id = "left";
  $("facts").append(dt, dd);
  fact("", "Check that the fingerprint matches the one in the terminal before sending.");
  if (!req.credentials.length) return say("No passkey is registered yet. Register one first.", true);
  $("form").hidden = false;
  tick = setInterval(left, 1000);
  left();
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

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const box = $("value");
  $("send").disabled = true;
  try {
    let sealed;
    try {
      sealed = await seal(box.value, req.pubkey, req.id, req.nonce);
    } finally {
      box.value = ""; // the plain value leaves the page here
    }
    const { challenge } = await challengeFor(req, sealed);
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
    const res = await fetch(`/secret/${encodeURIComponent(id)}/provide`, {
      method: "POST",
      cache: "no-store",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        credentialId: b64url(new Uint8Array(got.rawId)),
        ciphertext: sealed,
        authenticatorData: b64url(new Uint8Array(a.authenticatorData)),
        clientDataJSON: b64url(new Uint8Array(a.clientDataJSON)),
        signature: b64url(new Uint8Array(a.signature)),
      }),
    });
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
