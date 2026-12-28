import { describe, expect, test } from "bun:test";
import { bridgeAddress, httpsAddress, pairingText, type RunTailscale } from "../bridge/mobile/pairing";

const serveStatus = (web: object) => JSON.stringify({ TCP: { "443": { HTTPS: true } }, Web: web });
const tailscale = (answers: Record<string, string>): RunTailscale => async (args) => {
  const a = answers[args.join(" ")];
  if (a === undefined) throw new Error("not available");
  return a;
};

describe("the address a phone pairs with", () => {
  test("httpsAddress drops the trailing dot and port 443", () => {
    expect(httpsAddress("Box.tail1234.ts.net.")).toBe("https://box.tail1234.ts.net");
    expect(httpsAddress("box.tail1234.ts.net", 443)).toBe("https://box.tail1234.ts.net");
    expect(httpsAddress("box.tail1234.ts.net", 8443)).toBe("https://box.tail1234.ts.net:8443");
  });

  test("GM_PUBLIC_URL wins and tailscale isn't asked", async () => {
    const t: RunTailscale = async () => { throw new Error("asked"); };
    expect(await bridgeAddress(7341, { GM_PUBLIC_URL: "https://x.ts.net/" }, t)).toEqual({ url: "https://x.ts.net", serving: true });
  });

  test("the name tailscale serve already gives this port is used", async () => {
    const web = { "box.tail1234.ts.net:443": { Handlers: { "/": { Proxy: "http://127.0.0.1:7341" } } }, "other.tail1234.ts.net:8443": { Handlers: { "/": { Proxy: "http://127.0.0.1:9000" } } } };
    const t = tailscale({ "serve status --json": serveStatus(web) });
    expect(await bridgeAddress(7341, {}, t)).toEqual({ url: "https://box.tail1234.ts.net", serving: true });
    expect(await bridgeAddress(9000, {}, t)).toEqual({ url: "https://other.tail1234.ts.net:8443", serving: true });
  });

  test("a port is not mistaken for a longer one", async () => {
    const web = { "box.tail1234.ts.net:443": { Handlers: { "/": { Proxy: "http://127.0.0.1:73410" } } } };
    const t = tailscale({ "serve status --json": serveStatus(web), "status --json": JSON.stringify({ Self: { DNSName: "box.tail1234.ts.net." } }) });
    expect(await bridgeAddress(7341, {}, t)).toEqual({ url: "https://box.tail1234.ts.net", serving: false });
  });

  test("without serve it falls back to the machine's own name and says serve is missing", async () => {
    const t = tailscale({ "serve status --json": "{}", "status --json": JSON.stringify({ Self: { DNSName: "box.tail1234.ts.net." } }) });
    expect(await bridgeAddress(7341, {}, t)).toEqual({ url: "https://box.tail1234.ts.net", serving: false });
    expect(await pairingText(7341, {}, t)).toContain("tailscale serve --bg 7341");
  });

  test("with no tailscale there is nothing to pair, and it says so", async () => {
    expect(await bridgeAddress(7341, {}, tailscale({}))).toBeNull();
    expect(await pairingText(7341, {}, tailscale({}))).toContain("no Tailscale address");
  });

  test("the text carries the address as typed text and a code", async () => {
    const text = await pairingText(7341, { GM_PUBLIC_URL: "https://box.tail1234.ts.net" });
    expect(text).toContain("https://box.tail1234.ts.net");
    expect(text).toContain("█");
  });

  test("a window too narrow for the code gets the address and a word why", async () => {
    const env = { GM_PUBLIC_URL: "https://box.tail1234.ts.net" };
    const narrow = await pairingText(7341, env, undefined, 20);
    expect(narrow).toContain("https://box.tail1234.ts.net");
    expect(narrow).toContain("too narrow");
    expect(narrow).not.toContain("█");
    expect(await pairingText(7341, env, undefined, 80)).toContain("█");
  });
});
