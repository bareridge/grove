// Fake `herdr terminal session observe <pane> --cols N --rows N`, compiled into
// a standalone binary by fake-herdr.ts so it spawns like the real one on every OS.
const args = process.argv.slice(2);
if (args.slice(0, 3).join(" ") !== "terminal session observe") {
  console.error(`unsupported: ${args.join(" ")}`);
  process.exit(2);
}
const socket = process.env.HERDR_SOCKET_PATH;
if (!socket) {
  console.error("no socket");
  process.exit(3);
}
// Like the real CLI, refuse a Windows pipe name: it wants the plain path.
if (/^\\\\[.?]\\pipe\\/i.test(socket)) {
  console.error("server_not_running");
  process.exit(4);
}
const frame = (text: string, full: boolean, seq: number) =>
  JSON.stringify({ type: "terminal.frame", seq, encoding: "ansi", width: 100, height: 40, full, bytes: Buffer.from(text).toString("base64") });
process.stdout.write(frame("\x1b[2J\x1b[Hhello from ", true, 1) + "\n");
process.stdout.write(frame(args[3] ?? "", false, 2) + "\n");
setTimeout(() => {}, 30_000);
