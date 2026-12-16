"""Merge and Done for worktree chats, against real temp git repos."""
import os, subprocess, sys, tempfile, time, unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckmergetest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(TMUX_SOCKS=["deckmergetest"], TMUXDIR=Path(TMP) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None,
    PREFS=Path(TMP, "prefs.json"), UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote")))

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
        self.chat = {"pane": "t.1", "cwd": self.wt, "working": False, "session": "sid1", "state": None, "menu": None}
        self.orig = (server.chats, server.deliver, server.tm, server.prefs_change)
        self.sent, self.tmcalls, self.pc = [], [], []
        server.chats = lambda: [self.chat]
        server.deliver = lambda pane, text, imgs=(), *_: self.sent.append((pane, text))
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
    def test_done_gone_chat_is_an_error(self):
        self.chat["pane"] = "t.2"; self.assertEqual(server.done("t.1"), {"error": "That chat isn't running."}); self.assertEqual(self.tmcalls, [])
    def test_done_refuses_a_question(self):
        for k, v in (("menu", {"question": "?"}), ("state", "waiting")):
            self.chat.update(menu=None, state=None); self.chat[k] = v
            self.assertEqual(server.done("t.1"), {"error": "It's waiting for an answer. Answer it or end it first."})
        self.assertEqual(self.tmcalls, [])
    def test_done_keeps_a_worktree_another_chat_uses(self):
        other = {"pane": "t.2", "cwd": self.wt + "/sub", "working": False, "session": "sid2", "state": None, "menu": None}; os.makedirs(other["cwd"])
        server.chats = lambda: [self.chat, other]; r = server.done("t.1")
        self.assertFalse(r["removed"]); self.assertEqual(r["kept"], "The worktree is kept: another chat is using it."); self.assertTrue(os.path.isdir(self.wt))
    def test_merge_delivery_failure_is_reported(self):
        commit(self.wt, "b"); commit(self.r, "c"); server.deliver = lambda pane, text, imgs=(), *_: "tmux said no"
        self.assertEqual(server.merge("t.1"), {"error": "tmux said no"}); self.assertEqual(server.MERGES, {})
    def test_failed_git_status_is_blocked(self):
        orig = server.git
        server.git = lambda cwd, *a, **k: (1, "") if a[:1] == ("status",) and cwd == self.wt else orig(cwd, *a, **k)
        try: s = self.state()
        finally: server.git = orig
        self.assertEqual(s["state"], "blocked")
    def test_merges_of_gone_chats_are_dropped(self):
        server.WATCH.clear(); self.watch(False); server.MERGES["t.1"] = {"at": time.time(), "base": "main"}; server.MERGES["t.9"] = {"at": time.time(), "base": "main"}
        self.watch(False); self.assertNotIn("t.9", server.MERGES); self.assertIn("t.1", server.MERGES); server.WATCH.clear()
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

    def watch(self, busy):
        self.chat.update(state=None, menu=None, working=busy, title="Feat", name="feat"); server.watch_once()
    def test_merge_asked_mid_turn_waits_for_the_next_turn(self):
        fin = []; orig = server.finish_merge; server.finish_merge = lambda p, fail=None: fin.append((p, fail))
        try:
            server.WATCH.clear(); self.watch(False); self.watch(True); w = server.WATCH["t.1"]; w["busy"] -= 30
            commit(self.wt, "b"); Path(self.wt, "u").write_text("u"); server.MERGES["t.1"] = {"at": time.time(), "base": "main"}  # asked while the turn was running
            self.watch(False); time.sleep(0.2); self.assertEqual(fin, [])  # the turn that was running isn't the answer; the chat isn't ready either
            self.watch(True); server.WATCH["t.1"]["busy"] = time.time() + 1; self.watch(False); time.sleep(0.2); self.assertEqual(fin, [("t.1", None)])
        finally: server.finish_merge = orig; server.WATCH.clear()
    def test_merge_expires_and_idle_ready_finishes(self):
        fin = []; orig = server.finish_merge; server.finish_merge = lambda p, fail=None: fin.append((p, fail))
        try:
            server.WATCH.clear(); self.watch(False); server.MERGES["t.1"] = {"at": time.time() - 7300, "base": "main"}; self.watch(False); time.sleep(0.2)
            self.assertEqual(fin, [("t.1", "the chat didn't finish getting ready in time.")]); fin.clear(); server.MERGES.clear()
            commit(self.wt, "b"); server.MERGES["t.1"] = {"at": time.time(), "base": "main"}; self.watch(False); time.sleep(0.2); self.assertEqual(fin, [("t.1", None)])
        finally: server.finish_merge = orig; server.WATCH.clear()
    def test_one_finish_per_pass(self):
        fin = []; orig = server.finish_merge; server.finish_merge = lambda p, fail=None: fin.append(p)
        try:
            server.WATCH.clear(); self.watch(False); self.watch(True); server.WATCH["t.1"]["busy"] = time.time() + 1
            commit(self.wt, "b"); server.MERGES["t.1"] = {"at": time.time() - 7300, "base": "main"}  # turn end, expiry and ready all apply at once
            self.watch(False); time.sleep(0.2); self.assertEqual(fin, ["t.1"]); self.assertEqual(server.MERGES, {})
        finally: server.finish_merge = orig; server.WATCH.clear()
    def test_finish_merge_expired_message(self):
        server.MERGES["t.1"] = {"at": 0, "base": "main"}; got = []; orig = server.push_all; server.push_all = lambda m, skip=(): got.append(m) or []
        try: server.finish_merge("t.1", "the chat didn't finish getting ready in time.")
        finally: server.push_all = orig
        self.assertEqual(got[0]["body"], "Merge needs you: the chat didn't finish getting ready in time."); self.assertEqual(server.MERGES, {})

if __name__ == "__main__": unittest.main()
