// Windows: keep bao in a Job Object that kills it when the bridge goes (the way the
// POSIX killer in bao.ts bounds a run), through kernel32 with bun:ffi. Only a real Windows
// machine confirms it; everything else (the watchdog, stopping bao, restarting sealed)
// is the same on every OS. Imported nowhere else, and does nothing off Windows.
//
// JOBOBJECT_EXTENDED_LIMIT_INFORMATION (x64) is 144 bytes; its BasicLimitInformation
// starts it, with LimitFlags at offset 16. JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE is 0x2000.
// The class number for SetInformationJobObject is JobObjectExtendedLimitInformation = 9.
let job: bigint | null = null;

/** Puts the process in a job that dies with the bridge. Best effort: false when it can't be done. */
export function winKillOnClose(pid: number, platform: string = process.platform): boolean {
  if (platform !== "win32") return false;
  try {
    // bun:ffi only exists in Bun, and only this branch needs it.
    const { dlopen, FFIType, ptr } = require("bun:ffi");
    const k = dlopen("kernel32.dll", {
      CreateJobObjectW: { args: [FFIType.ptr, FFIType.ptr], returns: FFIType.u64 },
      SetInformationJobObject: { args: [FFIType.u64, FFIType.i32, FFIType.ptr, FFIType.u32], returns: FFIType.i32 },
      OpenProcess: { args: [FFIType.u32, FFIType.i32, FFIType.u32], returns: FFIType.u64 },
      AssignProcessToJobObject: { args: [FFIType.u64, FFIType.u64], returns: FFIType.i32 },
    }).symbols;
    if (job === null) {
      // One job for the bridge's life: it closes when the bridge's process ends.
      const h = k.CreateJobObjectW(null, null) as bigint;
      if (!h) return false;
      const info = new Uint8Array(144);
      new DataView(info.buffer).setUint32(16, 0x2000, true);
      if (!k.SetInformationJobObject(h, 9, ptr(info), info.length)) return false;
      job = h;
    }
    const PROCESS_SET_QUOTA = 0x0100;
    const PROCESS_TERMINATE = 0x0001;
    const proc = k.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid) as bigint;
    return !!proc && !!k.AssignProcessToJobObject(job, proc);
  } catch {
    return false;
  }
}
