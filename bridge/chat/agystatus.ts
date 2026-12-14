// agy keeps no model or usage numbers in its transcript, but its screen's last line
// shows them: "auto · Gemini 4 Carbon · medium" (mode · model · reasoning effort).
export interface AgyStatus {
  mode: string;
  model: string;
  effort: string;
}

const LINE = /([A-Za-z][A-Za-z-]*)\s·\s([^·\n]+?)\s·\s(low|medium|high|xhigh|max)\s*$/;

export function parseAgyStatus(screen: string): AgyStatus | null {
  const lines = screen.split("\n");
  for (let i = lines.length - 1; i >= 0 && i >= lines.length - 6; i--) {
    const m = lines[i].match(LINE);
    if (m) return { mode: m[1], model: m[2].trim(), effort: m[3] };
  }
  return null;
}
