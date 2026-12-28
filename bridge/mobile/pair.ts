// `bun run pair` and `grove bridge pair` (which adds --fit): shows this machine's bridge address as a QR code for the app to scan.
import { pairingText } from "./pairing";

const columns = process.argv.includes("--fit") ? process.stdout.columns : undefined;
console.log(await pairingText(Number(process.env.GM_PORT) || 7341, process.env, undefined, columns));
