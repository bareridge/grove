// The two pages the share extension serves itself, so they work on a bridge with no web app:
// a watch link's viewer (a live, read-only chat with a box for messages that wait for the
// owner), and a prompt link opened in a browser (the draft, and a button into the app).
// Each is one self-contained document under a strict Content-Security-Policy.
import { randomBytes } from "node:crypto";
import type { Prompt } from "./prompt";

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

const STYLE = `
:root{--bg:#f7f7f5;--fg:#1d1d1b;--muted:#6b6b66;--card:#fff;--line:#e2e2dd;--accent:#2f6f4f;--user:#e8f0eb;--warn:#8a5a00}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--fg:#ececea;--muted:#9a9a94;--card:#1e1e1c;--line:#33332f;--accent:#7cc39b;--user:#203028;--warn:#e0b050}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:12px 16px;z-index:1}
h1{font-size:16px;margin:0}
.sub{color:var(--muted);font-size:13px}
main{max-width:760px;margin:0 auto;padding:12px 16px 140px}
.item{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:8px 0;white-space:pre-wrap;overflow-wrap:anywhere}
.user{background:var(--user)}
.queued{opacity:.7;font-style:italic}
.kind{font-size:12px;color:var(--muted);margin-bottom:2px}
details summary{cursor:pointer;color:var(--muted)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.45 ui-monospace,monospace;margin:6px 0 0}
.note{color:var(--muted);text-align:center;margin:24px 0}
.warn{color:var(--warn)}
footer{position:fixed;left:0;right:0;bottom:0;background:var(--bg);border-top:1px solid var(--line);padding:10px 16px}
form{max-width:760px;margin:0 auto;display:flex;gap:8px}
textarea{flex:1;min-height:44px;max-height:30vh;font:inherit;padding:8px;border-radius:8px;border:1px solid var(--line);background:var(--card);color:var(--fg)}
button,.button{font:inherit;padding:8px 14px;border-radius:8px;border:0;background:var(--accent);color:var(--bg);cursor:pointer;text-decoration:none;display:inline-block}
button[disabled]{opacity:.5;cursor:default}
#sent{max-width:760px;margin:0 auto 6px;font-size:13px;color:var(--muted)}
`;

function headers(nonce: string): Record<string, string> {
  return {
    "content-type": "text/html; charset=utf-8",
    "cache-control": "no-store",
    "referrer-policy": "no-referrer",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "content-security-policy": `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`,
  };
}

/** The viewer of a watch link. The token is in the page's fragment; the page sends it as a header. */
export function watchPage(machine: string): Response {
  const nonce = randomBytes(16).toString("base64");
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Watching an agent</title><style nonce="${nonce}">${STYLE}</style></head><body>
<header><h1 id="title">Watching an agent on ${esc(machine)}</h1><div class="sub" id="sub">Connecting…</div></header>
<main id="chat"><p class="note">Connecting…</p></main>
<footer><div id="sent"></div><form id="form"><textarea id="text" maxlength="2000" placeholder="A message to the agent: its owner approves it first" aria-label="Message"></textarea><button id="send">Send</button></form></footer>
<script nonce="${nonce}">
(() => {
  const token = location.hash.slice(1);
  const $ = (id) => document.getElementById(id);
  const chat = $("chat"), sub = $("sub"), sent = $("sent");
  const items = new Map();
  let order = [], expires = 0, ended = false, status = "", waitingWhy = "";
  const mine = new Map();
  const hdr = { "x-share-token": token };
  function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function render() {
    chat.textContent = "";
    if (!order.length) chat.append(el("p", "note", waitingWhy || "Nothing in this chat yet."));
    for (const id of order) {
      const it = items.get(id); if (!it) continue;
      const d = el("div", "item " + (it.kind === "user" ? "user" : "") + (it.queued ? " queued" : ""));
      if (it.kind === "tool") {
        const det = el("details"); det.append(el("summary", null, (it.tool || "tool") + (it.summary ? ": " + it.summary : "")));
        if (it.detail) det.append(el("pre", null, it.detail));
        if (it.result) det.append(el("pre", it.result.ok ? null : "warn", it.result.text));
        d.append(det);
      } else if (it.kind === "thinking") {
        const det = el("details"); det.append(el("summary", null, "Thinking")); det.append(el("pre", null, it.text || "")); d.append(det);
      } else if (it.kind === "card") {
        d.append(el("div", "kind", it.card && it.card.command || "output"));
        d.append(el("pre", null, it.card && it.card.text || ""));
      } else {
        if (it.kind !== "assistant") d.append(el("div", "kind", it.kind === "user" ? "Prompt" : it.kind));
        d.append(document.createTextNode(it.text || ""));
      }
      chat.append(d);
    }
    window.scrollTo(0, document.body.scrollHeight);
  }
  function head() {
    const left = Math.max(0, Math.round((expires - Date.now()) / 60000));
    sub.textContent = ended ? ended : [status && "Agent " + status, expires && left + " min left on this link"].filter(Boolean).join(" · ");
  }
  function showSent() {
    sent.textContent = [...mine.values()].map((m) => "“" + m.text.slice(0, 40) + (m.text.length > 40 ? "…" : "") + "”: " + m.state).join("  ·  ");
  }
  function on(ev) {
    if (ev.type === "hello") { $("title").textContent = "Watching " + ev.folder + " (" + ev.repo + ") on " + ev.machine; expires = ev.expires; }
    else if (ev.type === "chat") {
      if (ev.reset) { items.clear(); order = []; }
      for (const it of ev.items || []) { if (!items.has(it.id)) order.push(it.id); items.set(it.id, it); }
      for (const id of ev.removed || []) { items.delete(id); order = order.filter((x) => x !== id); }
      waitingWhy = ""; render();
    } else if (ev.type === "waiting") { waitingWhy = ev.reason; if (!order.length) render(); }
    else if (ev.type === "agent") { status = ev.status; }
    else if (ev.type === "message") { const m = mine.get(ev.id); if (m) { m.state = ev.state; showSent(); } }
    else if (ev.type === "end") {
      ended = ev.reason; $("send").disabled = true; $("text").disabled = true;
      for (const m of mine.values()) if (m.state === "waiting for the owner") m.state = "not sent";
      showSent();
    }
    head();
  }
  async function listen(delay) {
    if (ended) return;
    try {
      const r = await fetch("/share/watch/events", { headers: hdr, cache: "no-store" });
      if (!r.ok) { ended = (await r.json().catch(() => ({}))).error || "This link doesn't work."; $("send").disabled = true; head(); chat.textContent = ""; chat.append(el("p", "note", ended)); return; }
      delay = 500;
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await rd.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let i; while ((i = buf.indexOf("\\n\\n")) >= 0) {
          const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
          for (const line of chunk.split("\\n")) if (line.startsWith("data: ")) { try { on(JSON.parse(line.slice(6))); } catch {} }
        }
      }
    } catch {}
    if (!ended) { sub.textContent = "Reconnecting…"; setTimeout(() => listen(Math.min(delay * 2, 8000)), delay); }
  }
  $("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const text = $("text").value; if (!text.trim()) return;
    $("send").disabled = true;
    try {
      const r = await fetch("/share/watch/message", { method: "POST", headers: { ...hdr, "content-type": "application/json" }, body: JSON.stringify({ text }) });
      const j = await r.json().catch(() => ({}));
      if (r.ok) { mine.set(j.id, { text, state: "waiting for the owner" }); $("text").value = ""; }
      else mine.set("e" + Date.now(), { text, state: j.error || "not sent" });
      showSent();
    } finally { $("send").disabled = !!ended; }
  });
  if (!token) { ended = "This link is missing its token: open the whole link you were given."; head(); chat.textContent = ""; chat.append(el("p", "note", ended)); $("send").disabled = true; return; }
  setInterval(head, 30000);
  listen(500);
})();
</script></body></html>`;
  return new Response(html, { headers: headers(nonce) });
}

/** A prompt link opened in a browser: the draft, checked, and a button that opens it in the app. Nothing is sent. */
export function promptPage(p: Prompt | string, appLink: string): Response {
  const nonce = randomBytes(16).toString("base64");
  const body =
    typeof p === "string"
      ? `<h1>Prompt link</h1><p class="warn">${esc(p)}</p>`
      : `<h1>A prompt for ${esc(p.folder ? `${p.folder} (${p.repo})` : p.repo)}</h1>
<p class="sub">Made by this bridge. Opening it makes a draft: nothing is sent until you send it.</p>
<div class="item">${esc(p.text)}</div>
<p><a class="button" href="${esc(appLink)}">Open in Grove Mobile</a> <button id="copy">Copy the prompt</button></p>
<script nonce="${nonce}">document.getElementById("copy").onclick=()=>navigator.clipboard.writeText(${JSON.stringify(p.text).replace(/</g, "\\u003c")});</script>`;
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Prompt link</title><style nonce="${nonce}">${STYLE}</style></head><body><main>${body}</main></body></html>`;
  return new Response(html, { status: typeof p === "string" ? 400 : 200, headers: headers(nonce) });
}
