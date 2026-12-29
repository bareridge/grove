// What the bottom of an Antigravity screen says about the agent's state. herdr
// reads only the last two lines, so a status line under agy's footer (grove's own
// is one) hides a dialog or a turn from it, and the pane reads as idle. The same
// rules as grove's (grove_helper_msg.py, agy_shows).
import type { AgentStatus, PaneInfo } from "../herdr";

// A dialog's row of key hints. "enter Select" with "tab Complete" is the slash menu, which opens as you type.
const DIALOG = /^\s*↑\/↓ Navigate\b.*(?:tab Amend|esc Skip|enter Confirm|enter Select\b(?!.*tab Complete))/;
const WORKING = /^\s*(?:─{3,}\s*)?esc to cancel\b/;

export function agyShows(screen: string): "blocked" | "working" | null {
  const last = screen.split("\n").filter((l) => l.trim()).slice(-6);
  if (last.some((l) => DIALOG.test(l))) return "blocked";
  return last.some((l) => WORKING.test(l)) ? "working" : null;
}

const settled: AgentStatus[] = ["working", "blocked"];

/** A snapshot's Antigravity panes get the status their screens show, where herdr reads them as at rest. */
export async function correctAgyStatus(panes: PaneInfo[], read: (paneId: string) => Promise<string>) {
  await Promise.all(
    panes
      .filter((p) => p.agent === "agy" && !settled.includes(p.agent_status))
      .map(async (p) => {
        try {
          p.agent_status = agyShows(await read(p.pane_id)) ?? p.agent_status;
        } catch {} // a pane that just closed keeps what herdr said
      }),
  );
}
