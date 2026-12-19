// The pairing page: registers a passkey with the bridge, approved with the one-time code the
// terminal printed (`grove secret pair-browser`). Only public data leaves the page.
import { b64url, unb64 } from "./seal.js";

const $ = (id) => document.getElementById(id);
const say = (text, bad) => {
  $("status").textContent = text;
  $("status").className = bad ? "bad" : "";
};
const post = (path, body) =>
  fetch(path, { method: "POST", cache: "no-store", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

/** Makes the passkey for a challenge and sends it to finish, with `proof` ({code} or {request}) saying who allowed it. */
async function register(b, proof) {
  const cred = await navigator.credentials.create({
    publicKey: {
      challenge: unb64(b.challenge),
      rp: { id: location.hostname, name: "Grove bridge" },
      user: { id: unb64(b.user), name: "grove", displayName: "Grove" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -8 }],
      authenticatorSelection: { residentKey: "preferred", userVerification: "required" },
      attestation: "none",
      // Only where the bridge has the vault from a browser on (`b.prf`): a security key offers PRF only for a credential made
      // with it. One without PRF registers as before; with the vault off nothing is added.
      ...(b.prf === true ? { extensions: { prf: {} } } : {}),
      timeout: 60000,
    },
  });
  const r = cred.response;
  const done = await post("/secret/pair/finish", {
    ...proof,
    name: $("name").value.trim(),
    credentialId: b64url(new Uint8Array(cred.rawId)),
    publicKey: b64url(new Uint8Array(r.getPublicKey())),
    alg: r.getPublicKeyAlgorithm(),
    authenticatorData: b64url(new Uint8Array(r.getAuthenticatorData())),
    clientDataJSON: b64url(new Uint8Array(r.clientDataJSON)),
  });
  if (!done.ok) throw new Error("refused");
  $("form").hidden = true;
  $("phone").hidden = true;
  say("Passkey registered. You can approve secrets with it now.");
}

$("phone").addEventListener("click", async () => {
  $("phone").disabled = true;
  try {
    const ask = await post("/secret/pair/phone", { name: $("name").value.trim() });
    if (!ask.ok) {
      say(ask.status === 409 || ask.status === 429 ? "Another registration is waiting or there were too many asks. Wait a few minutes, or use the code from the terminal." : "No phone is paired to approve this. Use the code from the terminal.", true);
      return;
    }
    const b = await ask.json();
    $("match").textContent = b.match;
    $("matchbox").hidden = false;
    say("Waiting for your phone. Approve only if the card shows this match code.");
    let state = "waiting";
    while (state === "waiting") {
      await new Promise((r) => setTimeout(r, 1500));
      const res = await fetch(`/secret/pair/phone/${b.id}`, { cache: "no-store" });
      state = res.ok ? (await res.json()).state : "expired";
    }
    $("matchbox").hidden = true;
    if (state !== "approved") {
      say(state === "denied" ? "Your phone declined it." : "That ran out of time. Try again.", true);
      return;
    }
    await register(b, { request: b.id });
  } catch {
    say("That didn't work. Try again, or use the code.", true);
  } finally {
    $("phone").disabled = false;
  }
});

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("go").disabled = true;
  try {
    const code = $("code").value.trim();
    const begin = await post("/secret/pair/begin", { code });
    if (!begin.ok) throw new Error("code");
    const b = await begin.json();
    await register(b, { code });
  } catch {
    say("That didn't work. Check the code (it lasts five minutes, once) and try again.", true);
    $("go").disabled = false;
  }
});
