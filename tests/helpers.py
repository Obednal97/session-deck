"""What the test modules share. Importing it drops the deck settings the run inherited, once: run from a deck chat, they are the live
deck's (its DECK_SECRETS, DECK_SOCKET, DECK_ENGINES), so a test could read its secrets or take over its socket. Only once, as unittest
imports every module before it runs any and server reads some settings when called: each module's boot() adds to what earlier ones set.
A module imports it with its own folder on sys.path (`python3 -m unittest tests/test_x.py` from the repo puts only the repo there)."""
import os, subprocess, sys, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _k in [k for k in os.environ if k.startswith(("DECK_", "TMUX", "RCLAUDE_")) or k == "CODEX_HOME"]: del os.environ[_k]

def boot(tmp, sock, **env):
    """server, imported with this module's temp folder and throwaway tmux server name; env adds or overrides settings."""
    os.environ.update(DECK_SECRETS=tmp, DECK_STORE=f"{tmp}/passkeys.json", DECK_PREFS=f"{tmp}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                      DECK_TMUX_SOCKET=sock, DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=tmp, CLAUDE_CONFIG_DIR=f"{tmp}/claude", DECK_FOLDERS=tmp,
                      DECK_SSH_HOSTS=f"{tmp}/ssh-hosts.json", **env)
    import server
    server.UPL, server.PUSH_FILE, server.RMIR = Path(tmp, "uploads"), Path(tmp, "push.json"), Path(tmp, "remote")  # never the live deck's
    return server

def pinned(server, pins, after=None):
    """setUpModule and tearDownModule that set `pins` on server, then put the old values back (after running `after`). Patches made at
    import would all land at once, the last module's winning, and another module's tests would meet the wrong tmux server or ssh."""
    saved = {}
    def setUpModule():
        saved.update({k: getattr(server, k) for k in pins})
        for k, v in pins.items(): setattr(server, k, v)
    def tearDownModule():
        try:
            if after: after()
        finally:
            for k, v in saved.items(): setattr(server, k, v)
            saved.clear()
    return setUpModule, tearDownModule

def sandbox(server, tmp, sock, **pins):
    """pinned() for the usual case: chats a test starts are `cat` in its own tmux server under tmp (never through launchd), killed afterwards."""
    return pinned(server, dict(TMUX_SOCKS=[sock], TMUXDIR=Path(tmp) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None, UPL=Path(tmp, "uploads"),
                               PUSH_FILE=Path(tmp, "push.json"), RMIR=Path(tmp, "remote"), **pins), after=lambda: subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True))

def serve(ts=False):
    """The deck's HTTP handler on a free local port, in a background thread; ts=True: as the Tailscale route sees it."""
    import server
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.H); s.daemon_threads, s.ts = True, ts
    threading.Thread(target=s.serve_forever, daemon=True).start(); return s

def until(fn, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if (v := fn()): return v
        time.sleep(0.05)
    return fn()
