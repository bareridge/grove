// `bun run pair` and `grove bridge pair` (which adds --grove): shows this machine's bridge address as a QR code for the app to scan.
import { pairing } from "./pairing";

const grove = process.argv.includes("--grove") ? { columns: process.stdout.columns } : undefined;
const { text, found } = await pairing(Number(process.env.GM_PORT) || 7341, process.env, undefined, grove);
console.log(text);
// 3, apart from a crash's 1: grove bridge pair exits non-zero with nothing more to say. bun run pair exits 0 as before.
if (grove && !found) process.exitCode = 3;
