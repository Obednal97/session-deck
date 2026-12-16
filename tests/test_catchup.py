"""Catch-up: a fake `claude -p` (a shell script) stands in for Haiku."""
import json, os, subprocess, sys, tempfile, unittest, uuid
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckcatchtest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(TMUX_SOCKS=["deckcatchtest"], TMUXDIR=Path(TMP) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None,
    PROJ=Path(TMP, "projects"), CATCHUP_DIR=Path(TMP, "catchup"), UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote")), after=lambda: subprocess.run(["tmux", "-L", "deckcatchtest", "kill-server"], capture_output=True))

def line(role, text):
    return json.dumps({"type": role, "cwd": "/root", "timestamp": "2026-11-18T10:00:00Z", "message": {"role": role, "content": [{"type": "text", "text": text}]}}) + "\n"

def tool(name, inp, tid, out):
    a = {"type": "assistant", "cwd": "/root", "timestamp": "2026-11-18T10:00:00Z", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}
    u = {"type": "user", "cwd": "/root", "timestamp": "2026-11-18T10:00:00Z", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": out}]}}
    return json.dumps(a) + "\n" + json.dumps(u) + "\n"

class Catchup(unittest.TestCase):
    def setUp(self):
        self.sid = str(uuid.uuid4())
        self.f = server.PROJ / "-root" / f"{self.sid}.jsonl"; self.f.parent.mkdir(parents=True, exist_ok=True)
        self.f.write_text(line("user", "build the thing") + line("assistant", "done") + line("user", "now fix it"))
        self.count = Path(TMP, f"count-{self.sid}")
        self.old = server.CATCHUP_CMD, server.CATCHUP_TIMEOUT
    def tearDown(self): server.CATCHUP_CMD, server.CATCHUP_TIMEOUT = self.old
    def fake(self, out, pre=""):
        server.CATCHUP_CMD = ["/bin/sh", "-c", f"cat >/dev/null; echo x >> {self.count}; {pre} printf '%s' '{out}'"]
    def runs(self): return len(self.count.read_text().split()) if self.count.exists() else 0

    def test_makes_and_caches(self):
        self.fake('{"asked":"A","where":"B","move":"C"}')
        self.assertEqual(server.make_catchup(self.sid)["move"], "C")
        c = server.catchup(self.sid); self.assertEqual((c["asked"], c["where"], c["move"], c["stale"]), ("A", "B", "C", False))
        server.make_catchup(self.sid); self.assertEqual(self.runs(), 1)
        with open(self.f, "a") as fh: fh.write(line("assistant", "more"))
        self.assertTrue(server.catchup(self.sid)["stale"])

    def test_clips(self):
        self.fake('{"asked":"A","where":"B","move":"' + "m" * 300 + '"}')
        m = server.make_catchup(self.sid)["move"]; self.assertEqual(len(m), 80); self.assertTrue(m.endswith("…"))

    def test_failures_are_logged(self):
        import contextlib, io
        def run():
            b = io.StringIO()
            with contextlib.redirect_stdout(b): server.make_catchup(self.sid)
            return b.getvalue().strip()
        self.fake("nope"); self.assertEqual(run(), f"catchup {self.sid[:8]}: failed (no JSON)")
        with open(self.f, "a") as fh: fh.write(line("assistant", "more"))
        self.fake("not signed in", pre="exit 1;"); self.assertEqual(run(), f"catchup {self.sid[:8]}: failed (exit 1)")
        with open(self.f, "a") as fh: fh.write(line("assistant", "more"))
        server.CATCHUP_CMD, server.CATCHUP_TIMEOUT = ["/bin/sh", "-c", "sleep 5"], 1; self.assertEqual(run(), f"catchup {self.sid[:8]}: failed (timed out)")

    def test_bad_output_not_retried(self):
        self.fake("nope")
        self.assertIsNone(server.make_catchup(self.sid)); self.assertIsNone(server.catchup(self.sid))
        server.make_catchup(self.sid); self.assertEqual(self.runs(), 1)
        with open(self.f, "a") as fh: fh.write(line("assistant", "more"))
        server.make_catchup(self.sid); self.assertEqual(self.runs(), 2)

    def test_timeout(self):
        server.CATCHUP_CMD, server.CATCHUP_TIMEOUT = ["/bin/sh", "-c", "sleep 5"], 1
        self.assertIsNone(server.make_catchup(self.sid))

    def test_input_cut(self):
        self.f.write_text(line("user", "first " * 5) + line("user", "latest ask") + line("assistant", "r" * 20000))
        t = server.catchup_input(self.f)
        self.assertLessEqual(len(t), 6000); self.assertIn("first first first first first", t); self.assertTrue(t.startswith("First request:"))

    def test_input_has_the_latest_turns_activity(self):
        self.f.write_text(line("user", "build it") + tool("Bash", {"command": "rm -rf old"}, "t0", "gone") + line("user", "commit hello")
                          + tool("Write", {"file_path": "/r/hello.txt", "content": "hi"}, "t1", "ok") + tool("Bash", {"command": "git commit -m 'add hello'"}, "t2", "\n[main d9b8970] add hello\n 1 file changed")
                          + line("assistant", "done"))
        t = server.catchup_input(self.f)
        self.assertIn("What it did since the latest request:", t); self.assertIn("- Write: /r/hello.txt", t)
        self.assertIn("- Bash: git commit -m 'add hello' → [main d9b8970] add hello", t); self.assertNotIn("rm -rf old", t)  # an earlier turn's
        self.assertLess(t.index("What it did"), t.index("Latest reply:"))

    def test_input_has_git_state(self):
        r = Path(tempfile.mkdtemp()); g = lambda *a: subprocess.run(["git", "-C", str(r), *a], capture_output=True, check=True)
        g("init", "-q", "-b", "main"); (r / "a").write_text("x"); g("add", "."); g("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "init")
        (r / "b").write_text("y")
        t = server.catchup_input(self.f, str(r))
        self.assertIn("Git: on main, 1 uncommitted file", t)
        self.assertNotIn("Git:", server.catchup_input(self.f, TMP))  # not a repo: no line

    def test_input_cut_with_activity(self):
        self.f.write_text(line("user", "ask") + "".join(tool("Bash", {"command": f"step {i} " + "x" * 150}, f"t{i}", "ok") for i in range(80)) + line("assistant", "r" * 20000))
        t = server.catchup_input(self.f); self.assertLessEqual(len(t), 6000); self.assertIn("step 79", t)  # the newest steps kept

    def test_make_catchup_passes_the_chat_folder(self):
        r = Path(tempfile.mkdtemp()); subprocess.run(["git", "-C", str(r), "init", "-q", "-b", "main"], check=True)
        got = Path(TMP, f"stdin-{self.sid}")
        server.CATCHUP_CMD = ["/bin/sh", "-c", f"cat > {got}; printf '%s' '{{\"asked\":\"A\",\"where\":\"B\",\"move\":\"C\"}}'"]
        server.make_catchup(self.sid, str(r)); self.assertIn("Git: on main", got.read_text())

    def test_long_requests_keep_the_activity(self):
        self.f.write_text(line("user", "a" * 5000) + line("user", "b" * 5000) + tool("Bash", {"command": "make test\n  --all"}, "t1", "ok: 12 passed") + line("assistant", "r" * 9000))
        t = server.catchup_input(self.f)
        self.assertLessEqual(len(t), 6000); self.assertIn("- Bash: make test --all \u2192 ok: 12 passed", t); self.assertIn("Latest reply:", t)

    def test_disabled(self):
        server.CATCHUP_CMD = None; self.assertIsNone(server.make_catchup(self.sid))

if __name__ == "__main__": unittest.main()
