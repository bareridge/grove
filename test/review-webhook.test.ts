// The review webhook: the one route with no login, guarded by the signature alone.
import { createHmac } from "node:crypto";
import { describe, expect, test } from "bun:test";
import type { BridgeHost } from "../bridge/extension";
import { MAX_BODY, review, validSignature } from "../bridge/review";

const SECRET = "whsec-for-tests";
const sign = (body: string, secret = SECRET) => "sha256=" + createHmac("sha256", secret).update(body).digest("hex");

function setup(secret: string | undefined = SECRET) {
  const calls: { args: string[]; env?: Record<string, string> }[] = [];
  const logs: string[] = [];
  let fail = false;
  const x = review({ secret, run: async (args, opts) => (calls.push({ args, env: opts?.env }), fail ? Promise.reject(Object.assign(new Error("x"), { stderr: "no way\n" })) : "Added the label\n") })({ log: (l: string) => logs.push(l) } as unknown as BridgeHost);
  const route = x.publicHttp!["/review/webhook"];
  const post = (body: string, headers: Record<string, string>) => route(new Request("http://x/review/webhook", { method: "POST", body, headers }), { url: new URL("http://x/review/webhook"), user: "", cors: {}, origin: "" }) as Promise<Response>;
  return { x, post, calls, logs, failNext: () => (fail = true) };
}

describe("the review webhook", () => {
  test("a valid signature on a check_run runs grove review-press with the body, and the secret reaches only that child", async () => {
    const { post, calls } = setup();
    const body = JSON.stringify({ action: "requested_action" });
    const res = await post(body, { "x-hub-signature-256": sign(body), "x-github-event": "check_run" });
    expect(res.status).toBe(202);
    expect(calls).toHaveLength(1);
    expect(calls[0].args).toEqual(["review-press", "--webhook", "--signature", sign(body)]);
    expect(Buffer.from(calls[0].env!.GROVE_REVIEW_WEBHOOK_BODY, "base64").toString()).toBe(body);
    expect(calls[0].env!.GROVE_REVIEW_WEBHOOK_SECRET).toBe(SECRET);
  });

  test("no signature, a wrong one, a body altered after signing, or no secret: 401 and nothing runs", async () => {
    const { post, calls } = setup();
    const body = '{"a":1}';
    for (const headers of [{} as Record<string, string>, { "x-hub-signature-256": sign(body, "other") }, { "x-hub-signature-256": sign(body + " ") }, { "x-hub-signature-256": "sha256=zz" }, { "x-hub-signature-256": sign(body).slice(7) }]) {
      expect((await post(body, { ...headers, "x-github-event": "check_run" })).status).toBe(401);
    }
    const none = setup("");
    expect((await none.post(body, { "x-hub-signature-256": sign(body), "x-github-event": "check_run" })).status).toBe(401);
    expect(calls).toHaveLength(0);
    expect(none.calls).toHaveLength(0);
  });

  test("another event (a ping) is acknowledged and dropped; a body that is too large is refused", async () => {
    const { post, calls } = setup();
    const ping = '{"zen":"x"}';
    expect((await post(ping, { "x-hub-signature-256": sign(ping), "x-github-event": "ping" })).status).toBe(204);
    const big = "x".repeat(MAX_BODY + 1);
    expect((await post(big, { "x-hub-signature-256": sign(big), "x-github-event": "check_run" })).status).toBe(413);
    expect(calls).toHaveLength(0);
  });

  test("only POST; a grove that refuses is logged and answered 202, never an error GitHub would retry", async () => {
    const { x, post, logs, failNext } = setup();
    const get = await (x.publicHttp!["/review/webhook"](new Request("http://x/review/webhook"), { url: new URL("http://x/review/webhook"), user: "", cors: {}, origin: "" }) as Promise<Response>);
    expect(get.status).toBe(405);
    failNext();
    const body = "{}";
    expect((await post(body, { "x-hub-signature-256": sign(body), "x-github-event": "check_run" })).status).toBe(202);
    expect(logs.join("\n")).toContain("no way");
  });

  test("validSignature is false without a secret and for a header that is not sha256=<hex>", () => {
    const b = new TextEncoder().encode("x");
    expect(validSignature("", b, sign("x"))).toBe(false);
    expect(validSignature(SECRET, b, null)).toBe(false);
    expect(validSignature(SECRET, b, sign("x"))).toBe(true);
  });
});
