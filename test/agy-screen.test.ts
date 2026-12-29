import { expect, test } from "bun:test";
import { agyShows } from "../bridge/chat/agyscreen";
import { HerdrClient } from "../bridge/herdr";
import { SessionState } from "../bridge/state";
import { startFakeHerdr } from "./fake-herdr";

// The bottom of agy 1.6.4's screens with a status line under its footer.
const RULE = "─".repeat(60);
const STATUS = "Model · 5h 3% · weekly 1%";
const DIALOG = `Requesting permission for:\n   date\n> 1. Yes\n  2. No\n\n  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command\nesc to cancel    auto · high\n${STATUS}`;
const PICK = `> 1. Left\n  2. Right\n  ↑/↓ Navigate · enter Select\nesc to cancel\n${STATUS}`;
const WORKING = `streamed text\n${RULE}\n>\n${RULE}\nesc to cancel    auto · high\n${STATUS}`;
const AT_REST = `done\n${RULE}\n>\n${RULE}\n? for shortcuts\n${STATUS}`;
const SLASH = `> /mo\n  /model\n  ↑/↓ Navigate · enter Select · tab Complete\n${STATUS}`;

test("what an agy screen shows", () => {
  expect([DIALOG, PICK, WORKING, AT_REST, SLASH].map(agyShows)).toEqual(["blocked", "blocked", "working", null, null]);
});

test("an agy pane herdr calls idle is sent as its screen shows it; another agent's is not read", async () => {
  const pane = (id: string, agent: string) => ({ pane_id: id, terminal_id: id, workspace_id: "w1", tab_id: "w1:t1", focused: false, agent, agent_status: "idle" });
  const herdr = await startFakeHerdr({ panes: [pane("w1:p1", "agy"), pane("w1:p2", "claude")] });
  herdr.setScreen("w1:p1", DIALOG);
  herdr.setScreen("w1:p2", DIALOG);
  const state = new SessionState(new HerdrClient(herdr.socketPath));
  try {
    await state.refresh();
    expect(Object.fromEntries(state.view.panes.map((p) => [p.pane_id, p.status]))).toEqual({ "w1:p1": "blocked", "w1:p2": "idle" });
    expect(herdr.calls.filter((c) => c.method === "pane.read").map((c) => c.params.pane_id)).toEqual(["w1:p1"]);
  } finally {
    state.stop();
    herdr.close();
  }
});
