// `bun run pair`: shows this machine's bridge address as a QR code for the app to scan.
import { pairingText } from "./pairing";

console.log(await pairingText(Number(process.env.GM_PORT) || 7341));
