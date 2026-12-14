// A small QR code encoder, so the bridge can show its own address as a code in the terminal
// without a dependency. Byte mode, error correction level M, versions 1 to 10 (up to 213 bytes:
// far more than an https address needs). Follows ISO/IEC 18004; test/qr.test.ts checks the
// structure and test/qr-fixture.ts holds a code that a real scanner (zbar) read back.

const ECC_PER_BLOCK_M = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26];
const BLOCKS_M = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5];
export const MAX_VERSION = 10;

function rawModules(ver: number): number {
  let n = (16 * ver + 128) * ver + 64;
  if (ver >= 2) {
    const a = Math.floor(ver / 7) + 2;
    n -= (25 * a - 10) * a - 55;
    if (ver >= 7) n -= 36;
  }
  return n;
}

const rawCodewords = (ver: number) => Math.floor(rawModules(ver) / 8);
const dataCodewords = (ver: number) => rawCodewords(ver) - ECC_PER_BLOCK_M[ver]! * BLOCKS_M[ver]!;

// GF(256) with the QR polynomial 0x11D.
const EXP = new Uint8Array(512);
const LOG = new Uint8Array(256);
for (let i = 0, x = 1; i < 255; i++) {
  EXP[i] = x;
  LOG[x] = i;
  x <<= 1;
  if (x & 0x100) x ^= 0x11d;
}
for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255]!;
const mul = (a: number, b: number) => (a === 0 || b === 0 ? 0 : EXP[LOG[a]! + LOG[b]!]!);

function reedSolomon(data: number[], degree: number): number[] {
  // Generator: the product of (x - 2^i) for i < degree.
  let gen = [1];
  for (let i = 0; i < degree; i++) {
    const next = new Array<number>(gen.length + 1).fill(0);
    for (let j = 0; j < gen.length; j++) {
      next[j]! ^= gen[j]!;
      next[j + 1]! ^= mul(gen[j]!, EXP[i]!);
    }
    gen = next;
  }
  const rem = new Array<number>(degree).fill(0);
  for (const b of data) {
    const factor = b ^ rem.shift()!;
    rem.push(0);
    for (let i = 0; i < degree; i++) rem[i]! ^= mul(gen[i + 1]!, factor);
  }
  return rem;
}

function alignmentPositions(ver: number): number[] {
  if (ver === 1) return [];
  const n = Math.floor(ver / 7) + 2;
  const size = ver * 4 + 17;
  const step = Math.ceil((ver * 4 + 4) / (n * 2 - 2)) * 2;
  const out = [6];
  for (let pos = size - 7; out.length < n; pos -= step) out.splice(1, 0, pos);
  return out;
}

/** The bytes of `text` as the codewords of the smallest version that holds them, with their error correction. */
function codewords(text: string): { ver: number; words: number[] } {
  const bytes = [...new TextEncoder().encode(text)];
  let ver = 1;
  for (; ver <= MAX_VERSION; ver++) {
    const countBits = ver < 10 ? 8 : 16;
    if (4 + countBits + bytes.length * 8 <= dataCodewords(ver) * 8) break;
  }
  if (ver > MAX_VERSION) throw new Error("Too much text for a QR code here");

  const bits: number[] = [];
  const put = (v: number, n: number) => { for (let i = n - 1; i >= 0; i--) bits.push((v >>> i) & 1); };
  put(0b0100, 4);
  put(bytes.length, ver < 10 ? 8 : 16);
  for (const b of bytes) put(b, 8);
  const capacity = dataCodewords(ver) * 8;
  put(0, Math.min(4, capacity - bits.length));
  while (bits.length % 8) bits.push(0);
  const data: number[] = [];
  for (let i = 0; i < bits.length; i += 8) data.push(parseInt(bits.slice(i, i + 8).join(""), 2));
  for (let pad = 0xec; data.length < dataCodewords(ver); pad ^= 0xec ^ 0x11) data.push(pad);

  // Split into blocks (the later blocks are one codeword longer), add each one's error correction, interleave.
  const nBlocks = BLOCKS_M[ver]!;
  const eccLen = ECC_PER_BLOCK_M[ver]!;
  const shortCount = nBlocks - (rawCodewords(ver) % nBlocks);
  const shortLen = Math.floor(rawCodewords(ver) / nBlocks);
  const blocks: number[][] = [];
  const eccs: number[][] = [];
  for (let i = 0, k = 0; i < nBlocks; i++) {
    const len = shortLen - eccLen + (i < shortCount ? 0 : 1);
    const d = data.slice(k, k + len);
    k += len;
    blocks.push(d);
    eccs.push(reedSolomon(d, eccLen));
  }
  const words: number[] = [];
  for (let i = 0; i < shortLen - eccLen + 1; i++) for (const b of blocks) if (i < b.length) words.push(b[i]!);
  for (let i = 0; i < eccLen; i++) for (const e of eccs) words.push(e[i]!);
  return { ver, words };
}

export type Qr = { size: number; dark: boolean[][] };

/** The QR code of `text`: `dark[y][x]` is true for a dark module. */
export function encodeQr(text: string): Qr {
  const { ver, words } = codewords(text);
  const size = ver * 4 + 17;
  let dark = Array.from({ length: size }, () => new Array<boolean>(size).fill(false));
  const fixed = Array.from({ length: size }, () => new Array<boolean>(size).fill(false));
  const set = (g: boolean[][], x: number, y: number, v: boolean, mark = true) => {
    g[y]![x] = v;
    if (mark) fixed[y]![x] = true;
  };

  // Timing patterns.
  for (let i = 0; i < size; i++) {
    set(dark, 6, i, i % 2 === 0);
    set(dark, i, 6, i % 2 === 0);
  }
  // Finders, with their separators.
  const finder = (cx: number, cy: number) => {
    for (let dy = -4; dy <= 4; dy++)
      for (let dx = -4; dx <= 4; dx++) {
        const x = cx + dx, y = cy + dy;
        if (x < 0 || y < 0 || x >= size || y >= size) continue;
        const d = Math.max(Math.abs(dx), Math.abs(dy));
        set(dark, x, y, d !== 2 && d !== 4);
      }
  };
  finder(3, 3);
  finder(size - 4, 3);
  finder(3, size - 4);
  // Alignment patterns, except where they would sit on a finder.
  const pos = alignmentPositions(ver);
  for (let i = 0; i < pos.length; i++)
    for (let j = 0; j < pos.length; j++) {
      if ((i === 0 && j === 0) || (i === 0 && j === pos.length - 1) || (i === pos.length - 1 && j === 0)) continue;
      for (let dy = -2; dy <= 2; dy++)
        for (let dx = -2; dx <= 2; dx++) set(dark, pos[i]! + dx, pos[j]! + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
    }

  const drawFormat = (g: boolean[][], mask: number) => {
    // Level M is 0; 10 bits of BCH error correction, then the fixed mask 0x5412.
    const data = (0 << 3) | mask;
    let rem = data;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    const bits = ((data << 10) | rem) ^ 0x5412;
    const bit = (i: number) => ((bits >>> i) & 1) !== 0;
    for (let i = 0; i <= 5; i++) set(g, 8, i, bit(i));
    set(g, 8, 7, bit(6));
    set(g, 8, 8, bit(7));
    set(g, 7, 8, bit(8));
    for (let i = 9; i < 15; i++) set(g, 14 - i, 8, bit(i));
    for (let i = 0; i < 8; i++) set(g, size - 1 - i, 8, bit(i));
    for (let i = 8; i < 15; i++) set(g, 8, size - 15 + i, bit(i));
    set(g, 8, size - 8, true);
  };
  drawFormat(dark, 0); // reserves the format area before the data goes in
  if (ver >= 7) {
    let rem = ver;
    for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
    const bits = (ver << 12) | rem;
    for (let i = 0; i < 18; i++) {
      const v = ((bits >>> i) & 1) !== 0;
      const a = size - 11 + (i % 3), b = Math.floor(i / 3);
      set(dark, a, b, v);
      set(dark, b, a, v);
    }
  }

  // The data, in the zigzag of two-module columns from the bottom right.
  let i = 0;
  for (let right = size - 1; right >= 1; right -= 2) {
    if (right === 6) right = 5;
    for (let vert = 0; vert < size; vert++)
      for (let j = 0; j < 2; j++) {
        const x = right - j;
        const upward = ((right + 1) & 2) === 0;
        const y = upward ? size - 1 - vert : vert;
        if (fixed[y]![x]) continue;
        dark[y]![x] = i < words.length * 8 && ((words[i >>> 3]! >>> (7 - (i & 7))) & 1) !== 0;
        i++;
      }
  }

  // Pick the mask with the lowest penalty (ties go to the lowest number), format bits included.
  let best: boolean[][] = dark, bestScore = Infinity;
  for (let m = 0; m < 8; m++) {
    const grid = dark.map((row) => row.slice());
    for (let y = 0; y < size; y++)
      for (let x = 0; x < size; x++) if (!fixed[y]![x] && maskBit(m, x, y)) grid[y]![x] = !grid[y]![x];
    drawFormat(grid, m);
    const score = penalty(grid);
    if (score < bestScore) { best = grid; bestScore = score; }
  }
  dark = best;
  return { size, dark };
}

function maskBit(m: number, x: number, y: number): boolean {
  switch (m) {
    case 0: return (x + y) % 2 === 0;
    case 1: return y % 2 === 0;
    case 2: return x % 3 === 0;
    case 3: return (x + y) % 3 === 0;
    case 4: return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
    case 5: return ((x * y) % 2) + ((x * y) % 3) === 0;
    case 6: return (((x * y) % 2) + ((x * y) % 3)) % 2 === 0;
    default: return (((x + y) % 2) + ((x * y) % 3)) % 2 === 0;
  }
}

function penalty(g: boolean[][]): number {
  const n = g.length;
  let score = 0;
  const lines = (get: (a: number, b: number) => boolean) => {
    for (let a = 0; a < n; a++) {
      // Runs of five or more of one color.
      let run = 1;
      for (let b = 1; b <= n; b++) {
        if (b < n && get(a, b) === get(a, b - 1)) run++;
        else {
          if (run >= 5) score += 3 + (run - 5);
          run = 1;
        }
      }
      // The finder-like pattern 1011101 with four light modules on either side.
      for (let b = 0; b + 11 <= n; b++) {
        const w = (k: number) => get(a, b + k);
        if (w(0) && !w(1) && w(2) && w(3) && w(4) && !w(5) && w(6) && !w(7) && !w(8) && !w(9) && !w(10)) score += 40;
        if (!w(0) && !w(1) && !w(2) && !w(3) && w(4) && !w(5) && w(6) && w(7) && w(8) && !w(9) && w(10)) score += 40;
      }
    }
  };
  lines((a, b) => g[a]![b]!);
  lines((a, b) => g[b]![a]!);
  for (let y = 0; y + 1 < n; y++)
    for (let x = 0; x + 1 < n; x++) {
      const c = g[y]![x]!;
      if (c === g[y]![x + 1] && c === g[y + 1]![x] && c === g[y + 1]![x + 1]) score += 3;
    }
  let darkCount = 0;
  for (const row of g) for (const c of row) if (c) darkCount++;
  score += Math.floor(Math.abs((darkCount * 100) / (n * n) - 50) / 5) * 10;
  return score;
}

/**
 * The code as text for a terminal: black modules on a white ground whatever the terminal's own
 * colors are, two rows of modules per line, with the quiet zone a scanner needs around it.
 */
export function renderQr(qr: Qr, quiet = 2): string {
  const at = (x: number, y: number) => x >= 0 && y >= 0 && x < qr.size && y < qr.size && qr.dark[y]![x]!;
  const lines: string[] = [];
  for (let y = -quiet; y < qr.size + quiet; y += 2) {
    let line = "\x1b[30;47m";
    for (let x = -quiet; x < qr.size + quiet; x++) {
      const top = at(x, y), bottom = at(x, y + 1);
      line += top && bottom ? "█" : top ? "▀" : bottom ? "▄" : " ";
    }
    lines.push(line + "\x1b[0m");
  }
  return lines.join("\n");
}
