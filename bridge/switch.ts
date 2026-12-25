// The moves between agents and accounts, one thread per Desk or worktree, for the phone:
// `grove timeline --json`, every field checked for its type. The phone draws it; grove
// decides what happened (a manual switch, a failover, a hand-back, a stop).

export interface SwitchEvent {
  /** Epoch seconds. */
  at: number;
  /** "switch", "failover", "handBack", "stopped", "refused", "settled", "abandoned" or "dropped"; a newer grove may say more. */
  event: string;
  from: string;
  to: string;
  account: string;
  /** How a "switch" was made: "manual". */
  via: string;
  why: string;
  agent: string;
  owner: string;
}

export interface SwitchThread {
  /** `<repo>/<folder>`, or `desk`. */
  target: string;
  /** The agent that has it now, when failover knows ("" when it doesn't). */
  owner: string;
  /** failover's state for it: "switching", "failed-over", "handing-back", "returned", "exhausted" or "". */
  phase: string;
  events: SwitchEvent[];
}

const str = (v: unknown) => (typeof v === "string" ? v : "");
const list = (v: unknown): any[] => (Array.isArray(v) ? v : []);

export function slimTimeline(doc: any): SwitchThread[] {
  return list(doc?.timeline)
    .filter((t) => t && typeof t === "object" && str(t.target))
    .map((t) => ({
      target: str(t.target),
      owner: str(t.owner),
      phase: str(t.phase),
      events: list(t.events)
        .filter((e) => e && typeof e === "object" && str(e.event) && typeof e.at === "number" && Number.isFinite(e.at))
        .map((e) => ({
          at: e.at as number,
          event: str(e.event),
          from: str(e.from),
          to: str(e.to),
          account: str(e.account),
          via: str(e.via),
          why: str(e.why),
          agent: str(e.agent),
          owner: str(e.owner),
        })),
    }));
}
