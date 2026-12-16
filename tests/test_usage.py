"""codex_usage(): Codex's rate limits from its newest rollout file."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
from http.server import ThreadingHTTPServer
from http.server import BaseHTTPRequestHandler
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckaivatest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_AIVA_SOCKET=f"{TMP}/no-aiva.sock", DECK_AIVA_KEY=f"{TMP}/no-deck.key", DECK_AIVA_LOCATION_SECRET_FILE=f"{TMP}/no-location.secret",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
# Never the real tmux servers or the real Aiva, even if another module imported server first: a chat a test starts (a Siri key that
# passed, /api/new) is `cat` in a throwaway tmux server under TMP, started from here, never through launchd.
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(TMUX_SOCKS=["deckaivatest"], TMUXDIR=Path(TMP) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None,
    AIVA_SOCK=os.environ["DECK_AIVA_SOCKET"], AIVA_KEY=Path(os.environ["DECK_AIVA_KEY"]), AIVA_LOC_SECRET=Path(os.environ["DECK_AIVA_LOCATION_SECRET_FILE"]),
    UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote"), FOLDERS=Path(TMP)), after=lambda: subprocess.run(["tmux", "-L", "deckaivatest", "kill-server"], capture_output=True))


def rollout(day, primary, secondary, p_reset=None, mtime=None):
    d = Path(CH, "sessions", "2026", "12", day); d.mkdir(parents=True, exist_ok=True)
    f = d / f"rollout-{day}.jsonl"
    rl = {"limit_id": "codex", "primary": {"used_percent": primary, "window_minutes": 300, "resets_at": p_reset or int(time.time()) + 3600},
          "secondary": {"used_percent": secondary, "window_minutes": 10080, "resets_at": int(time.time()) + 86400}, "plan_type": "team"}
    f.write_text(json.dumps({"type": "event_msg", "payload": {"type": "turn"}}) + "\n" + json.dumps({"type": "event_msg", "payload": {"type": "token_count", "rate_limits": rl}}) + "\n" + json.dumps({"type": "x"}) + "\n")
    if mtime: os.utime(f, (mtime, mtime))

CH = os.path.join(TMP, "codex")
class Usage(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(CH, ignore_errors=True); os.environ["CODEX_HOME"] = CH; server._cdx[0] = 0
    def test_codex_usage_reads_latest(self):
        rollout("13", 99, 99); rollout("14", 12, 40)
        u = server.codex_usage()
        self.assertEqual((u["h5"], u["week"], u["plan"]), (12, 40, "team"))
    def test_codex_reset_passed_reads_zero(self):
        rollout("14", 80, 40, p_reset=int(time.time()) - 10)
        self.assertEqual(server.codex_usage()["h5"], 0)
    def test_codex_none(self):
        self.assertIsNone(server.codex_usage())

if __name__ == "__main__": unittest.main()
