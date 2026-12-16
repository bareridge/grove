import { describe, expect, test } from "bun:test";
import { encodeQr, renderQr } from "../bridge/mobile/qr";
import { BOX_ADDRESS, BOX_ROWS } from "./qr-fixture";

describe("QR encoder", () => {
  test("a code a real scanner read back stays the same", () => {
    const q = encodeQr(BOX_ADDRESS);
    expect(q.dark.map((r) => r.map((c) => (c ? "#" : ".")).join(""))).toEqual(BOX_ROWS);
  });

  test("it grows with the text and keeps its finders and timing", () => {
    for (const [text, size] of [["https://a.ts.net", 25], [BOX_ADDRESS, 29], ["https://" + "x".repeat(100) + ".ts.net", 45], ["x".repeat(200), 57]] as const) {
      const q = encodeQr(text);
      expect(q.size).toBe(size);
      // Finder centres are dark, the ring inside each is light, and the timing row alternates.
      for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]] as const) {
        expect(q.dark[cy]![cx]).toBe(true);
        expect(q.dark[cy]![cx + 2]).toBe(false);
      }
      for (let i = 8; i < size - 8; i++) expect(q.dark[6]![i]).toBe(i % 2 === 0);
      expect(q.dark[size - 8]![8]).toBe(true); // the fixed dark module
    }
  });

  test("text too long for it is refused", () => {
    expect(() => encodeQr("x".repeat(300))).toThrow();
  });

  test("it draws two module rows per line, black on white, with a quiet zone", () => {
    const q = encodeQr(BOX_ADDRESS);
    const lines = renderQr(q).split("\n");
    expect(lines.length).toBe(Math.ceil((q.size + 4) / 2));
    expect(lines[0]).toContain("\x1b[30;47m");
    expect(lines[0]!.replace(/\x1b\[[0-9;]*m/g, "")).toBe(" ".repeat(q.size + 4));
  });
});
