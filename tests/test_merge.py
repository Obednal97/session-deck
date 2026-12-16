"""Merge and Done for worktree chats, against real temp git repos."""
import os, subprocess, sys, tempfile, unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckmergetest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.TMUX_SOCKS, server.TMUXDIR, server.launchd_run = ["deckmergetest"], Path(TMP) / f"tmux-{os.getuid()}", lambda *a, **k: None
server.PREFS = Path(TMP, "prefs.json")

def sh(cwd, *a): return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, text=True, check=True).stdout

def commit(cwd, name):
    Path(cwd, name).write_text(name); sh(cwd, "add", name); sh(cwd, "commit", "-qm", name)

def repo():
    r = os.path.realpath(tempfile.mkdtemp(dir=TMP)); sh(r, "init", "-q", "-b", "main"); commit(r, "a")
    wt = f"{r}/.claude/worktrees/feat"; sh(r, "worktree", "add", "-q", "-b", "worktree-feat", wt)
    return r, wt

class T(unittest.TestCase):
    def setUp(self):
        self.r, self.wt = repo(); server._wt.clear(); server.MERGES.clear()
        self.chat = {"pane": "t.1", "cwd": self.wt, "working": False, "session": "sid1"}
        self.orig = (server.chats, server.deliver, server.tm, server.prefs_change)
        self.sent, self.tmcalls, self.pc = [], [], []
        server.chats = lambda: [self.chat]
        server.deliver = lambda pane, text, imgs=(): self.sent.append((pane, text))
        server.tm = lambda *a, **k: self.tmcalls.append(a)
        server.prefs_change = lambda b: self.pc.append(b) or ({}, None)
    def tearDown(self): server.chats, server.deliver, server.tm, server.prefs_change = self.orig
    def state(self): return server.merge_state(server.worktree_of(self.wt))

    def test_worktree_of(self):
        os.makedirs(f"{self.wt}/sub"); w = server.worktree_of(f"{self.wt}/sub")
        self.assertEqual((w["name"], w["branch"], w["base"], w["root"]), ("feat", "worktree-feat", "main", self.r))
        self.assertIsNone(server.worktree_of(self.r)); self.assertIsNone(server.worktree_of(tempfile.mkdtemp(dir=TMP)))
    def test_state_nothing(self): self.assertEqual(self.state()["state"], "nothing")
    def test_state_ready_and_merge(self):
        commit(self.wt, "b"); s = self.state(); self.assertEqual((s["state"], s["ahead"]), ("ready", 1))
        self.assertEqual(server.merge("t.1"), {"merged": 1, "base": "main"})
        self.assertEqual(sh(self.r, "rev-parse", "HEAD"), sh(self.wt, "rev-parse", "HEAD"))
    def test_needs_chat_when_behind(self):
        commit(self.wt, "b"); commit(self.r, "c"); s = self.state(); self.assertEqual((s["state"], s["behind"]), ("needs-chat", 1))
        self.assertTrue(server.merge("t.1")["asked"]); self.assertIn("rebase onto main", self.sent[0][1]); self.assertIn("t.1", server.MERGES)
    def test_needs_chat_when_dirty(self):
        Path(self.wt, "u").write_text("u"); s = self.state(); self.assertEqual((s["state"], s["dirty"]), ("needs-chat", True))
    def test_blocked_dirty_main(self):
        Path(self.r, "a").write_text("changed"); s = self.state(); self.assertEqual(s["state"], "blocked"); self.assertIn("uncommitted changes", s["why"])
    def test_blocked_other_branch(self):
        sh(self.r, "switch", "-q", "-c", "other"); s = self.state()
        self.assertEqual((s["state"], s["why"]), ("blocked", "The main checkout is on other, not main."))
    def test_done_keeps_unmerged(self):
        commit(self.wt, "b"); r = server.done("t.1")
        self.assertEqual((r["ended"], r["archived"], r["removed"]), (True, "sid1", False)); self.assertIn("isn't merged", r["kept"])
        self.assertTrue(os.path.isdir(self.wt)); self.assertIn("worktree-feat", sh(self.r, "branch", "--list", "worktree-feat"))
        self.assertEqual(self.pc, [{"archive": "sid1"}]); self.assertEqual(self.tmcalls, [("t.1", "kill-pane", "-t", "{P}")])
    def test_done_removes_merged(self):
        commit(self.wt, "b"); server.merge("t.1"); r = server.done("t.1")
        self.assertTrue(r["removed"]); self.assertFalse(os.path.exists(self.wt)); self.assertEqual(sh(self.r, "branch", "--list", "worktree-feat"), "")
    def test_done_refuses_working(self):
        self.chat["working"] = True; self.assertEqual(server.done("t.1"), {"error": "It's still working. Stop it first, or wait."}); self.assertEqual(self.tmcalls, [])

    def test_done_refuses_remote(self):
        self.chat["remote"] = True
        for f in (server.done, server.merge): self.assertIn("this Mac's chats only", f("t.1")["error"])
        self.assertEqual((self.tmcalls, self.pc), ([], []))
    def test_detached_head_is_blocked_and_kept(self):
        commit(self.wt, "b"); sh(self.wt, "checkout", "-q", "--detach"); self.assertEqual(self.state()["state"], "blocked")
        r = server.done("t.1"); self.assertFalse(r["removed"]); self.assertTrue(os.path.isdir(self.wt)); self.assertIn("Can't tell", r["kept"])
    def test_unknown_branch_is_blocked(self):
        s = server.merge_state({**server.worktree_of(self.wt), "branch": "no-such"}); self.assertEqual(s["state"], "blocked"); self.assertIn("Can't tell", s["why"])
    def test_done_keeps_dirty(self):
        Path(self.wt, "u").write_text("u"); r = server.done("t.1")
        self.assertFalse(r["removed"]); self.assertIn("uncommitted", r["kept"]); self.assertTrue(os.path.isdir(self.wt))
    def test_merge_errors_for_blocked_and_nothing(self):
        self.assertIn("Nothing to merge", server.merge("t.1")["error"])
        Path(self.r, "a").write_text("changed"); self.assertIn("uncommitted changes", server.merge("t.1")["error"])
    def finish(self):
        got = []; orig = server.push_all; server.push_all = lambda m, skip=(): got.append(m) or []
        try: msg = server.finish_merge("t.1")
        finally: server.push_all = orig
        self.assertEqual(got, [msg]); return msg
    def test_finish_merge_ready(self):
        server.MERGES["t.1"] = {"at": 0, "base": "main"}; commit(self.wt, "b"); self.chat["title"] = "Feat"
        m = self.finish(); self.assertEqual((m["body"], m["title"], m["pane"]), ("Merged 1 commit into main", "Feat", "t.1"))
        self.assertEqual(sh(self.r, "rev-parse", "HEAD"), sh(self.wt, "rev-parse", "HEAD")); self.assertEqual(server.MERGES, {})
        commit(self.wt, "c"); commit(self.wt, "d"); server.MERGES["t.1"] = {"at": 0, "base": "main"}; self.assertEqual(self.finish()["body"], "Merged 2 commits into main")
    def test_finish_merge_still_dirty(self):
        server.MERGES["t.1"] = {"at": 0, "base": "main"}; commit(self.wt, "b"); Path(self.wt, "u").write_text("u")
        self.assertTrue(self.finish()["body"].startswith("Merge needs you: ")); self.assertEqual(server.MERGES, {}); self.assertEqual(self.sent, [])

if __name__ == "__main__": unittest.main()
