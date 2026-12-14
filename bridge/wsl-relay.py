# herdr relay for a grove whose herdr runs inside WSL (README: "More than one grove").
#
# The bridge on Windows can't open WSL's herdr socket (WSL 2 has no AF_UNIX interop),
# and starting wsl.exe for every request costs a quarter to a full second. So the bridge
# starts this once, through one long-lived wsl.exe, and talks to it over stdin/stdout:
# one JSON object per line, each naming a channel `c` the bridge numbers.
#
#   bridge -> relay  {"c":1,"open":"socket"}         connect a channel to herdr's socket
#                    {"c":2,"observe":{"pane":"w1:p1","cols":100,"rows":30}}
#                                                    run `herdr terminal session observe`
#                    {"c":1,"data":"<one line>"}      write a line to that socket
#                    {"c":1,"close":1}                close the channel
#   relay -> bridge  {"ready":1,"socket":...,"home":...,"distro":...}   once, at start
#                    {"c":1,"data":"<one line>"}      a line from the socket or observer
#                    {"c":1,"close":"<reason>"}       the channel ended
#
# Only those two things can be opened: herdr's own socket and its read-only observer.
# Closing stdin (the bridge exiting) ends every channel and the relay with it.
# Python 3 standard library only, as it ships with Ubuntu.
import json, os, selectors, shutil, signal, socket, subprocess, sys

session = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("HERDR_SESSION", "")
config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
path = os.environ.get("HERDR_SOCKET_PATH") or os.path.join(config, "herdr", *(["sessions", session] if session else []), "herdr.sock")
herdr = os.environ.get("HERDR_BIN") or shutil.which("herdr") or os.path.expanduser("~/.local/bin/herdr")
sel = selectors.DefaultSelector()
chans = {}
STDIN = object()


def emit(o):
    sys.stdout.write(json.dumps(o) + "\n")
    sys.stdout.flush()


def drop(c, why):
    ch = chans.pop(c, None)
    if not ch:
        return
    sel.unregister(ch["f"])
    p = ch["p"]
    if p:
        if p.poll() is None:
            p.kill()
        code = p.wait()
        err = p.stderr.read().decode("utf-8", "replace").strip()[-500:]
        p.stderr.close()
        if why == "closed" and code != 0:
            why = err or "observer exited %d" % code
    ch["f"].close()
    if why:
        emit({"c": c, "close": why})


def on_chan(c):
    ch = chans.get(c)
    if not ch:
        return
    try:
        b = os.read(ch["f"].fileno(), 65536)
    except OSError as e:
        return drop(c, str(e))
    if not b:
        return drop(c, "closed")
    *lines, ch["b"] = (ch["b"] + b).split(b"\n")
    for line in lines:
        emit({"c": c, "data": line.decode("utf-8", "replace")})


def on_message(m):
    c = m.get("c")
    if "open" in m:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(path)
        except OSError as e:
            s.close()
            return emit({"c": c, "close": "%s: %s" % (path, e.strerror or e)})
        chans[c] = {"f": s, "p": None, "b": b""}
        sel.register(s, selectors.EVENT_READ, c)
    elif "observe" in m:
        o = m["observe"]
        args = [herdr, "terminal", "session", "observe", str(o["pane"]), "--cols", str(int(o["cols"])), "--rows", str(int(o["rows"]))]
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        chans[c] = {"f": p.stdout, "p": p, "b": b""}
        sel.register(p.stdout, selectors.EVENT_READ, c)
    elif "data" in m:
        ch = chans.get(c)
        if ch and not ch["p"]:
            ch["f"].sendall(m["data"].encode() + b"\n")
    elif "close" in m:
        drop(c, "")


def main():
    buf = b""
    sel.register(sys.stdin.buffer, selectors.EVENT_READ, STDIN)
    emit({"ready": 1, "socket": path, "home": os.path.expanduser("~"), "distro": os.environ.get("WSL_DISTRO_NAME", "")})
    while True:
        for key, _ in sel.select():
            if key.data is not STDIN:
                on_chan(key.data)
                continue
            b = os.read(0, 65536)
            if not b:
                return
            *lines, buf = (buf + b).split(b"\n")
            for line in lines:
                if not line.strip():
                    continue
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                try:
                    on_message(m)
                except Exception as e:
                    drop(m.get("c"), "")
                    emit({"c": m.get("c"), "close": str(e) or type(e).__name__})


if __name__ == "__main__":
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    try:
        main()
    finally:
        for c in list(chans):
            ch = chans.pop(c)
            if ch["p"] and ch["p"].poll() is None:
                ch["p"].kill()
