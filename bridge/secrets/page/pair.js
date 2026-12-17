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

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("go").disabled = true;
  try {
    const code = $("code").value.trim();
    const begin = await post("/secret/pair/begin", { code });
    if (!begin.ok) throw new Error("code");
    const b = await begin.json();
    const cred = await navigator.credentials.create({
      publicKey: {
        challenge: unb64(b.challenge),
        rp: { id: location.hostname, name: "Grove bridge" },
        user: { id: unb64(b.user), name: "grove", displayName: "Grove" },
        pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -8 }],
        authenticatorSelection: { residentKey: "preferred", userVerification: "required" },
        attestation: "none",
        timeout: 60000,
      },
    });
    const r = cred.response;
    const done = await post("/secret/pair/finish", {
      code,
      name: $("name").value.trim(),
      credentialId: b64url(new Uint8Array(cred.rawId)),
      publicKey: b64url(new Uint8Array(r.getPublicKey())),
      alg: r.getPublicKeyAlgorithm(),
      authenticatorData: b64url(new Uint8Array(r.getAuthenticatorData())),
      clientDataJSON: b64url(new Uint8Array(r.clientDataJSON)),
    });
    if (!done.ok) throw new Error("refused");
    $("form").hidden = true;
    say("Passkey registered. You can approve secrets with it now.");
  } catch {
    say("That didn't work. Check the code (it lasts five minutes, once) and try again.", true);
    $("go").disabled = false;
  }
});
