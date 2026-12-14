// Made-up grove plugin documents in the real shape (grove plugin contract 1, #57): what a
// grove declares in `features.plugins`, a plugin's `status --json`, and its answers.
import { GROVE_DOC, GROVE_SELF } from "./grove-fixture";

/** `features.plugins` as `grove info --json` publishes it: one usable plugin, one not installed. */
export const PLUGINS_DECLARED = [
  { id: "notes", name: "Notes", command: ["grove-notes", "--quiet"], contract: 1, available: true, why: "" },
  { id: "chat", name: "Chat", command: ["grove-chat"], contract: 1, available: false, why: "grove-chat isn't on PATH" },
];

/** A grove that declares them, and a board that starts with it. */
export const GROVE_SELF_PLUGINS = { ...GROVE_SELF, features: { ...GROVE_SELF.features, plugins: PLUGINS_DECLARED } };
export const GROVE_DOC_PLUGINS = { ...GROVE_DOC, grove: GROVE_SELF_PLUGINS };

/** `grove-notes grove-plugin status --json`: a badge and a link on the fixture's one row, a panel, three actions. */
export const NOTES_STATUS = {
  rows: {
    "demo/quick-Thing": {
      badges: [{ text: "2 unread", tone: "attention" }],
      links: [{ label: "Open notes", url: "https://notes.example.test/demo/quick-Thing" }],
    },
    // A worktree that isn't on the board: nothing draws it.
    "demo/quick-Gone": { badges: [{ text: "old", tone: "info" }] },
  },
  panel: {
    title: "Notes",
    items: [
      { title: "Team room", subtitle: "3 people", url: "https://notes.example.test/room", actions: ["leave"] },
      { title: "Drafts", subtitle: "", url: "", actions: [] },
    ],
  },
  actions: [
    { id: "pin", label: "Pin a note", scope: "row", args: [{ name: "text", label: "Note", type: "string", required: true }] },
    { id: "leave", label: "Leave the room", scope: "panel", confirm: "Leave the team room?" },
    { id: "invite", label: "Invite", scope: "global", args: [{ name: "role", label: "Role", type: "enum", options: ["reader", "writer"], required: false }] },
  ],
};

export const NOTES_INFO = { id: "notes", name: "Notes", contract: 1, version: "0.1.0" };
export const NOTES_OK = { ok: true, message: "Pinned.", url: "https://notes.example.test/demo/quick-Thing#pin" };
export const NOTES_REFUSED = { error: "not_member", message: "You aren't in that room." };
