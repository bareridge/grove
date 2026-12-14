// A made-up agy prompt history (~/.gemini/antigravity-cli/history.jsonl) in the real
// shape: one line per prompt typed into agy, the newest last. Some lines have no
// conversationId, and slash commands carry type "slash_command".
export const AGY_OLD = "a1b2c3d4-0000-4000-8000-000000000001";
export const AGY_NEW = "a1b2c3d4-0000-4000-8000-000000000002";
export const AGY_OTHER = "a1b2c3d4-0000-4000-8000-000000000003";
export const AGY_FOLDER = "/home/me/dev/api/GH-7-Retry";

export const agyHistory = [
  { display: "look at the retry loop", timestamp: 1790000000000, workspace: AGY_FOLDER, conversationId: AGY_OLD },
  { display: "/usage", timestamp: 1790000100000, workspace: AGY_FOLDER, conversationId: AGY_OLD, type: "slash_command" },
  { display: "fix the flaky test", timestamp: 1790000200000, workspace: "/home/me/dev/web", conversationId: AGY_OTHER },
  { display: "start over on the retry", timestamp: 1790000300000, workspace: AGY_FOLDER, conversationId: AGY_NEW },
  { display: "an older prompt with no conversation", timestamp: 1790000400000, workspace: AGY_FOLDER },
];

export const agyHistoryText = agyHistory.map((r) => JSON.stringify(r)).join("\n") + "\n";
