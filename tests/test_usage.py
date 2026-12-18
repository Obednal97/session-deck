"""codex_usage(): Codex's rate limits from its newest rollout file."""
import json, os, shutil, sys, tempfile, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import boot, sandbox
TMP = tempfile.mkdtemp()
server = boot(TMP, "deckaivatest", DECK_AIVA_SOCKET=f"{TMP}/no-aiva.sock", DECK_AIVA_KEY=f"{TMP}/no-deck.key", DECK_AIVA_LOCATION_SECRET_FILE=f"{TMP}/no-location.secret")
setUpModule, tearDownModule = sandbox(server, TMP, "deckaivatest", AIVA_SOCK=os.environ["DECK_AIVA_SOCKET"], AIVA_KEY=Path(os.environ["DECK_AIVA_KEY"]), AIVA_LOC_SECRET=Path(os.environ["DECK_AIVA_LOCATION_SECRET_FILE"]), FOLDERS=Path(TMP))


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
