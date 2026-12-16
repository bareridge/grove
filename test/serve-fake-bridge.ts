// A real bridge over a fake herdr and a made-up grove, for clients in other languages to
// test against (python/tests/test_real_bridge.py). Prints {"port": N} once it listens,
// and runs until its stdin closes.
//   bun test/serve-fake-bridge.ts
import { startBridge } from "../bridge/server";
import { startFakeHerdr } from "./fake-herdr";
import { GROVE_DOC } from "./grove-fixture";

const fake = await startFakeHerdr();
const bridge = startBridge({
  host: "127.0.0.1",
  port: 0,
  socketPath: fake.socketPath,
  herdrBin: fake.herdrBin,
  allowUsers: [],
  allowLocal: true,
  name: "Fake",
  runGrove: async () => JSON.stringify(GROVE_DOC),
});
await bridge.ready;
console.log(JSON.stringify({ port: bridge.server.port }));
for await (const _ of Bun.stdin.stream()) {
}
bridge.stop();
fake.close();
process.exit(0);
