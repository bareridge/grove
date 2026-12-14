// Follows a JSONL file as it grows: reads what's there, then each new line.
import { open, stat } from "node:fs/promises";
import { watch, type FSWatcher } from "node:fs";

/** Big transcripts start this far from the end; the phone shows recent history. */
export const MAX_BACKLOG = 8 * 1024 * 1024;

export interface TailOptions {
  path: string;
  onLines: (lines: any[], initial: boolean) => void;
  onError?: (err: Error) => void;
  pollMs?: number;
}

export function tailJsonl({ path, onLines, onError, pollMs = 1000 }: TailOptions): () => void {
  let offset = -1;
  let partial = "";
  let stopped = false;
  let reading = false;
  let again = false;
  let watcher: FSWatcher | null = null;

  async function read() {
    if (stopped) return;
    if (reading) {
      again = true;
      return;
    }
    reading = true;
    try {
      const size = (await stat(path)).size;
      const initial = offset < 0;
      let skipFirst = false;
      if (initial) {
        offset = Math.max(0, size - MAX_BACKLOG);
        skipFirst = offset > 0;
      } else if (size < offset) {
        // Rewritten or truncated: start over.
        offset = 0;
        partial = "";
      }
      if (size > offset) {
        const fh = await open(path, "r");
        try {
          const buf = Buffer.alloc(size - offset);
          await fh.read(buf, 0, buf.length, offset);
          offset = size;
          let text = partial + buf.toString("utf8");
          const nl = text.lastIndexOf("\n");
          partial = nl < 0 ? text : text.slice(nl + 1);
          text = nl < 0 ? "" : text.slice(0, nl);
          const raw = text.split("\n");
          if (skipFirst) raw.shift();
          const lines: any[] = [];
          for (const l of raw) {
            if (!l.trim()) continue;
            try {
              lines.push(JSON.parse(l));
            } catch {}
          }
          if (lines.length || initial) onLines(lines, initial);
        } finally {
          await fh.close();
        }
      } else if (initial) {
        onLines([], true);
      }
    } catch (e: any) {
      onError?.(e);
    } finally {
      reading = false;
      if (again && !stopped) {
        again = false;
        read();
      }
    }
  }

  read();
  try {
    watcher = watch(path, () => read());
    watcher.on("error", () => {});
  } catch {}
  // fs.watch can miss events (network filesystems, editors replacing files).
  const timer = setInterval(read, pollMs);

  return () => {
    stopped = true;
    clearInterval(timer);
    watcher?.close();
  };
}
