// Reads a blocked agent's dialog off its screen (permission asks, questions,
// trust prompts) so the phone can show it as buttons.
//
// Claude Code draws numbered choices with a ❯ cursor:
//   Do you want to proceed?
//   ❯ 1. Yes
//     2. Yes, and don't ask again for npm commands
//     3. No, and tell Claude what to do differently (esc)
// AGY uses the same cursor list, with a "↑/↓ Navigate · enter Select" hint row.

export interface PromptOption {
  /** Position in the list, from 0. */
  index: number;
  label: string;
}

export interface ScreenPrompt {
  /** The lines above the choices: what is being asked about. */
  context: string;
  options: PromptOption[];
  /** Index of the option the cursor is on. */
  selected: number;
}

const CURSOR = /^[❯›>▶▸➤→●]\s*/;
const BORDER_ONLY = /^\s*[╭╮╰╯┌┐└┘─━│┃╌╍┄┅┈┉\s]*$/;
const NUMBERED = /^(\d{1,2})[.)]\s+(.+)$/;
const HINT = /(navigate|enter (to )?(select|confirm)|esc to cancel|tab amend|esc skip|\? for shortcuts)/i;

/** Drops a dialog's box drawing but keeps indentation, which marks wrapped text. */
function clean(line: string) {
  if (BORDER_ONLY.test(line)) return "";
  return line
    .replace(/^\s*[│┃]\s?/, "")
    .replace(/\s*[│┃]\s*$/, "")
    .replace(/\s+$/, "");
}

const indentOf = (l: string) => l.length - l.trimStart().length;

export function parseScreenPrompt(screen: string): ScreenPrompt | null {
  const lines = screen.split("\n").map(clean);
  // Find the last run of choice lines: numbered, or one cursor line among
  // siblings at the same indent.
  let end = -1;
  for (let i = lines.length - 1; i >= 0; i--) {
    const t = lines[i].trim();
    if (!t || HINT.test(t)) continue;
    if (NUMBERED.test(t.replace(CURSOR, ""))) {
      end = i;
      break;
    }
    // Stop once we pass the bottom area without finding choices.
    if (lines.length - i > 30) break;
  }
  if (end >= 0) {
    const optIndent = indentOf(lines[end].replace(CURSOR, ""));
    // The last option's wrapped lines sit below it, indented further.
    while (end + 1 < lines.length) {
      const next = lines[end + 1];
      if (!next.trim() || HINT.test(next) || indentOf(next) <= optIndent) break;
      end++;
    }
    let start = end;
    while (start - 1 >= 0) {
      const t = lines[start - 1].trim();
      if (NUMBERED.test(t.replace(CURSOR, ""))) start--;
      else if (!t || indentOf(lines[start - 1]) > optIndent) {
        // Wrapped option text or a blank inside the list: include only if an option sits above it.
        const above = lines.slice(Math.max(0, start - 3), start - 1).map((l) => l.trim().replace(CURSOR, ""));
        if (above.some((l) => NUMBERED.test(l))) start--;
        else break;
      } else break;
    }
    const options: PromptOption[] = [];
    let selected = 0;
    for (let i = start; i <= end; i++) {
      const raw = lines[i].trim();
      if (!raw) continue;
      const cursor = CURSOR.test(raw);
      const m = raw.replace(CURSOR, "").match(NUMBERED);
      if (m) {
        if (cursor) selected = options.length;
        options.push({ index: options.length, label: m[2].trim() });
      } else if (options.length) {
        options[options.length - 1].label += " " + raw;
      }
    }
    if (options.length < 2) return null;
    return { context: contextAbove(lines, start), options, selected };
  }

  // Unnumbered list: a cursor line plus sibling lines at the same indent.
  for (let i = lines.length - 1; i >= Math.max(0, lines.length - 30); i--) {
    const line = lines[i];
    const t = line.trim();
    if (!CURSOR.test(t) || HINT.test(t)) continue;
    const indent = line.length - line.trimStart().length;
    const sibling = (l: string) => {
      const ind = l.length - l.trimStart().length;
      const tt = l.trim();
      return !!tt && !HINT.test(tt) && (CURSOR.test(tt) ? ind === indent : Math.abs(ind - indent) <= 2);
    };
    let start = i;
    let stop = i;
    while (start - 1 >= 0 && sibling(lines[start - 1]) && i - start < 8) start--;
    while (stop + 1 < lines.length && sibling(lines[stop + 1]) && stop - i < 8) stop++;
    const opts = lines.slice(start, stop + 1).map((l) => l.trim());
    if (opts.length < 2) return null;
    return {
      context: contextAbove(lines, start),
      options: opts.map((l, index) => ({ index, label: l.replace(CURSOR, "") })),
      selected: i - start,
    };
  }
  return null;
}

function contextAbove(lines: string[], start: number) {
  const out: string[] = [];
  for (let i = start - 1; i >= 0 && out.length < 14; i--) {
    const t = lines[i].trim();
    if (t && BORDER_ONLY.test(t)) continue; // a divider line, such as ╌╌╌╌
    // A run of blank lines above a block ends the dialog.
    if (!t && out.length && !out[0]) break;
    out.unshift(t);
  }
  while (out.length && !out[0]) out.shift();
  while (out.length && !out[out.length - 1]) out.pop();
  return out.join("\n");
}

/** Keys that move the cursor to an option and pick it. */
export function keysToChoose(prompt: ScreenPrompt, index: number): string[] {
  const delta = index - prompt.selected;
  const move = Array(Math.min(Math.abs(delta), 20)).fill(delta < 0 ? "up" : "down");
  return [...move, "enter"];
}
