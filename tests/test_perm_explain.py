"""Permission prompts: the technical detail is read off the screen, and Haiku (a fake `claude -p` here) explains it in plain English."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckpermtest", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude", DECK_FOLDERS=TMP)
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's

RULE, DASH = "─" * 80, "╌" * 80
SCREEN = f"""⏺ Deleting the old folder and setting up git
  ⎿  $ rm -rf /work/demo/old && git init
{RULE}
 Bash command
 Delete the old folder and git init the demo directory
{DASH}
 │ rm -rf /work/demo/old && cd
 │  /work/demo && git init
{DASH}
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for rm -rf /work/demo/old and
      git init * commands in /work/demo
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No
 tab to amend · esc to cancel
"""

class PermExplain(unittest.TestCase):
    def setUp(self):
        self.old = server.CATCHUP_CMD; server.PERM_PLAIN.clear()
    def tearDown(self): server.CATCHUP_CMD = self.old

    def test_lowercase_amend_hint_keeps_the_detail(self):
        m = server.parse_menu(SCREEN)
        self.assertTrue(m["amend"]); self.assertEqual(m["question"], "Do you want to proceed?")
        self.assertTrue(m["detail"].startswith("Bash command\nDelete the old folder")); self.assertIn("rm -rf /work/demo/old", m["detail"])
        self.assertEqual(len(m["options"]), 4)

    def test_explains_once_then_serves_the_cache(self):
        out = json.dumps({"what": "Delete the old folder and start a git repo here.", "options": ["Runs it once.", "Runs it and stops asking for these.", "Runs it and stops asking for anything.", "Does not run it."]})
        n = Path(TMP, "runs"); n.unlink(missing_ok=True)
        server.CATCHUP_CMD = ["/bin/sh", "-c", f"cat > {TMP}/stdin; echo x >> {n}; printf '%s' '{out}'"]
        m = server.parse_menu(SCREEN)
        self.assertIsNone(server.perm_plain(m))  # not ready yet: it's worked out in the background
        for _ in range(50):
            p = server.perm_plain(m)
            if p: break
            time.sleep(0.1)
        self.assertEqual(p["what"], "Delete the old folder and start a git repo here."); self.assertEqual(p["options"][3], "Does not run it.")
        self.assertIn("rm -rf /work/demo/old", Path(TMP, "stdin").read_text()); self.assertIn("4. No", Path(TMP, "stdin").read_text())
        server.perm_plain(m); self.assertEqual(len(n.read_text().split()), 1)

    def test_bad_answer_or_wrong_count_is_dropped(self):
        server.CATCHUP_CMD = ["/bin/sh", "-c", "cat >/dev/null; printf '%s' '{\"what\": \"x\", \"options\": [\"only one\"]}'"]
        m = server.parse_menu(SCREEN); server.perm_plain(m)
        for _ in range(30): time.sleep(0.1)
        self.assertIsNone(server.perm_plain(m))

    def test_never_waits_on_the_catch_up(self):
        server.CATCHUP_CMD = ["/bin/sh", "-c", "sleep 5"]
        with server._catch_lock:  # a catch-up holds it while Haiku runs
            t = time.time(); server.perm_plain(server.parse_menu(SCREEN)); self.assertLess(time.time() - t, 0.5)

    def test_failure_retried_after_a_minute(self):
        server.CATCHUP_CMD = ["/bin/sh", "-c", "cat >/dev/null; echo nope"]
        m = server.parse_menu(SCREEN); server.perm_plain(m)
        for _ in range(30):
            if any(isinstance(v, float) for v in server.PERM_PLAIN.values()): break
            time.sleep(0.1)
        h = next(iter(server.PERM_PLAIN)); self.assertIsInstance(server.PERM_PLAIN[h], float)
        server.perm_plain(m); self.assertIsInstance(server.PERM_PLAIN[h], float)  # not yet
        server.CATCHUP_CMD = ["/bin/sh", "-c", "sleep 2"]; server.PERM_PLAIN[h] -= 61; server.perm_plain(m); self.assertIsNone(server.PERM_PLAIN[h])  # running again

    def test_no_detail_or_disabled_means_nothing(self):
        self.assertIsNone(server.perm_plain({"question": "Pick one?", "options": [{"label": "A"}, {"label": "B"}], "detail": None}))
        server.CATCHUP_CMD = None; self.assertIsNone(server.perm_plain(server.parse_menu(SCREEN)))

if __name__ == "__main__": unittest.main()
