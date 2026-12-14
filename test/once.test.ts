import { describe, expect, test } from "bun:test";
import { OnceKeys } from "../bridge/once";

describe("once keys", () => {
  test("a key is claimed once, until it expires or is released", () => {
    let now = 1_000;
    const o = new OnceKeys(() => now, 60_000, 10);
    expect(o.claim("a")).toBe(true);
    expect(o.claim("a")).toBe(false);
    o.release("a");
    expect(o.claim("a")).toBe(true);
    now += 60_001;
    expect(o.claim("a")).toBe(true);
  });

  test("keeps at most its limit, forgetting the oldest", () => {
    const o = new OnceKeys(() => 0, 60_000, 3);
    for (const k of ["a", "b", "c", "d"]) expect(o.claim(k)).toBe(true);
    expect(o.claim("a")).toBe(true); // forgotten
    expect(o.claim("d")).toBe(false);
  });

  test("valid keys are short non-empty strings", () => {
    expect(OnceKeys.valid("k-1")).toBe(true);
    for (const k of ["", 5, null, undefined, "x".repeat(129)]) expect(OnceKeys.valid(k)).toBe(false);
  });
});
