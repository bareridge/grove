// `bun run secrets:pair`: asks the running bridge for a one-time code to register a phone's key.
import { connect } from "node:net";
import { secretsConfigFromEnv } from "./index";

const path = secretsConfigFromEnv().socketPath!;
const c = connect(path);
let buf = "";
c.on("connect", () => c.write('{"op":"pair"}\n'));
c.on("data", (d) => (buf += d));
c.on("end", () => {
  const r = JSON.parse(buf);
  console.log(r.ok ? `Pairing code (5 minutes, once): ${r.code}` : r.error);
});
c.on("error", (e) => {
  console.error(`The bridge isn't listening on ${path}: ${e.message}`);
  process.exit(1);
});
