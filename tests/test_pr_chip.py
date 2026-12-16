"""The PR and checks chip: gh's JSON reduced, cached and refreshed in the background, and the CI-failed push."""
import json, os, subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckprtest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(TMUX_SOCKS=["deckprtest"], TMUXDIR=Path(TMP) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None,
    PREFS=Path(TMP, "prefs.json"), UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote")))

def sh(cwd, *a): return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, text=True, check=True).stdout

def repo(branch="feat"):
    r = os.path.realpath(tempfile.mkdtemp(dir=TMP)); sh(r, "init", "-q", "-b", "main"); Path(r, "a").write_text("a"); sh(r, "add", "a"); sh(r, "commit", "-qm", "a")
    if branch: sh(r, "checkout", "-q", "-b", branch)
    return r

# The shape of `gh pr view --json number,url,state,isDraft,mergedAt,statusCheckRollup,reviewDecision`, anonymised.
def run(name, status="COMPLETED", conclusion="SUCCESS"):
    return {"__typename": "CheckRun", "completedAt": "2026-01-01T00:00:10Z", "conclusion": conclusion, "detailsUrl": "https://example.com/runs/1/job/2",
            "name": name, "startedAt": "2026-01-01T00:00:00Z", "status": status, "workflowName": "CI"}
def ctx(state): return {"__typename": "StatusContext", "context": "deploy", "startedAt": "2026-01-01T00:00:00Z", "state": state, "targetUrl": "https://example.com/d"}
def pr(checks, state="OPEN", draft=False, merged=None, n=123):
    return {"isDraft": draft, "mergedAt": merged, "number": n, "reviewDecision": "", "state": state, "statusCheckRollup": checks, "url": f"https://github.com/o/r/pull/{n}"}

class Reduce(unittest.TestCase):
    def test_states(self):
        r = server.pr_reduce
        self.assertEqual(r(pr([run("a"), run("b", conclusion="SKIPPED")])), {"number": 123, "url": "https://github.com/o/r/pull/123", "state": "open", "checks": "passing"})
        self.assertEqual(r(pr([], draft=True))["state"], "draft")
        self.assertEqual(r(pr([], state="CLOSED"))["state"], "closed")
        self.assertEqual(r(pr([], state="MERGED", merged="2026-01-01T00:00:00Z"))["state"], "merged")
        self.assertEqual(r(pr([], draft=True, merged="2026-01-01T00:00:00Z"))["state"], "merged")

    def test_checks(self):
        c = lambda *x: server.pr_reduce(pr(list(x)))["checks"]
        self.assertEqual(c(), "none")
        self.assertEqual(c(run("a"), run("b", "IN_PROGRESS", "")), "pending")
        self.assertEqual(c(run("a", "QUEUED", "")), "pending")
        self.assertEqual(c(run("a"), ctx("PENDING")), "pending")
        self.assertEqual(c(run("a"), run("b", conclusion="FAILURE")), "failing")
        self.assertEqual(c(run("a", "IN_PROGRESS", ""), run("b", conclusion="FAILURE")), "failing")  # one has failed: that's the news
        self.assertEqual(c(ctx("FAILURE")), "failing"); self.assertEqual(c(ctx("ERROR")), "failing")
        self.assertEqual(c(run("a", conclusion="TIMED_OUT")), "failing")
        self.assertEqual(c(ctx("SUCCESS"), run("a", conclusion="NEUTRAL"), run("b", conclusion="CANCELLED")), "passing")
        self.assertEqual(c(run("a", conclusion="SKIPPED")), "passing")

    def test_url_must_be_github(self):
        for u in ("https://example.com/o/r/pull/1", "http://github.com/o/r/pull/1", "javascript:alert(1)", "https://github.com.evil.example/x", None, 5):
            self.assertEqual(server.pr_reduce({**pr([]), "url": u})["url"], "")
        self.assertEqual(server.pr_reduce(pr([]))["url"], "https://github.com/o/r/pull/123")

    def test_junk(self):
        for j in (None, [], {}, {"number": "1"}, "x"): self.assertIsNone(server.pr_reduce(j))

class Fetch(unittest.TestCase):
    def setUp(self):
        self.orig = (server.GH, subprocess.run); server.GH = "/x/gh"
    def tearDown(self): server.GH = self.orig[0]; server.subprocess.run = self.orig[1]
    def fake(self, rc=0, out="", err="", exc=None):
        calls = []
        def f(argv, **k):
            calls.append((argv, k))
            if exc: raise exc
            return subprocess.CompletedProcess(argv, rc, out, err)
        server.subprocess.run = f; return calls

    def test_argv_cwd_timeout(self):
        calls = self.fake(out=json.dumps(pr([run("a", "IN_PROGRESS", "")])))
        got = server.pr_fetch("/some/root", "feat")
        self.assertEqual(got[1], 60); self.assertEqual(got[0]["checks"], "pending")
        argv, k = calls[0]
        self.assertEqual(argv[:4], ["/x/gh", "pr", "view", "feat"]); self.assertIsInstance(argv, list)
        self.assertEqual(k["cwd"], "/some/root"); self.assertTrue(k["timeout"])

    def test_ttls(self):
        self.fake(out=json.dumps(pr([run("a")]))); self.assertEqual(server.pr_fetch("/r", "b")[1], 300)
        self.fake(rc=1, err='no pull requests found for branch "b"'); self.assertEqual(server.pr_fetch("/r", "b"), (None, 300))
        self.fake(rc=1, err="HTTP 401"); self.assertEqual(server.pr_fetch("/r", "b"), (False, 60))  # False: failed, keep the old answer
        self.fake(out="not json"); self.assertEqual(server.pr_fetch("/r", "b"), (False, 60))
        self.fake(exc=subprocess.TimeoutExpired("gh", 30)); self.assertEqual(server.pr_fetch("/r", "b"), (False, 60))
        self.fake(exc=FileNotFoundError()); self.assertEqual(server.pr_fetch("/r", "b"), (False, 60))

    def test_at_most_three_gh_runs_at_once(self):
        live, top, lock, gate = [0], [0], threading.Lock(), threading.Event()
        def f(argv, **k):
            with lock: live[0] += 1; top[0] = max(top[0], live[0])
            gate.wait(2)
            with lock: live[0] -= 1
            return subprocess.CompletedProcess(argv, 1, "", "no pull requests found")
        server.subprocess.run = f
        ts = [threading.Thread(target=server.pr_fetch, args=("/r", f"b{i}")) for i in range(8)]
        [t.start() for t in ts]; time.sleep(.3); gate.set(); [t.join(5) for t in ts]
        self.assertEqual(top[0], 3)

class Cache(unittest.TestCase):
    def setUp(self):
        self.orig = (server.GH, server.pr_fetch); server.GH = "/x/gh"
        server._PRB.clear(); server._PRC.clear()
        self.calls, self.ans, self.gate = [], (None, 300), threading.Event(); self.gate.set()
        def fetch(root, br):
            self.calls.append((root, br)); self.gate.wait(5); return self.ans
        server.pr_fetch = fetch
    def tearDown(self): server.GH, server.pr_fetch = self.orig; self.gate.set(); self.settle()
    def settle(self):
        for t in [t for t in threading.enumerate() if t is not threading.current_thread() and t.daemon and t.is_alive() and "_pr_job" in repr(t._target)]: t.join(5)

    def test_first_read_returns_at_once_then_fills(self):
        r = repo(); P = {"number": 5, "url": "u", "state": "open", "checks": "passing"}; self.ans = (P, 300); self.gate.clear()
        t0 = time.time(); self.assertIsNone(server.pr_of(r)); self.assertLess(time.time() - t0, 1)  # gh is still running: the read never waits for it
        self.gate.set(); self.settle()
        self.assertEqual(server.pr_of(r), P); self.settle()
        self.assertEqual(self.calls, [(r, "feat")])

    def test_cached_within_ttl_and_refreshed_after(self):
        r = repo(); self.ans = ({"number": 1, "url": "u", "state": "open", "checks": "pending"}, 60); server.pr_of(r); self.settle()
        for _ in range(3): server.pr_of(r); self.settle()
        self.assertEqual(len(self.calls), 1)
        server._PRB[(r, "feat")]["at"] -= 100; server._PRC[r]["at"] -= 31
        self.ans = ({"number": 1, "url": "u", "state": "open", "checks": "failing"}, 300)
        self.assertEqual(server.pr_of(r)["checks"], "pending"); self.settle()  # the old one is served while the refresh runs
        self.assertEqual(len(self.calls), 2); self.assertEqual(server.pr_of(r)["checks"], "failing")

    def test_no_pr_is_cached(self):
        r = repo(); server.pr_of(r); self.settle()
        for _ in range(3): self.assertIsNone(server.pr_of(r)); self.settle()
        self.assertEqual(len(self.calls), 1)

    def test_one_fetch_for_chats_in_the_same_branch(self):
        r = repo(); d = Path(r, "sub"); d.mkdir()
        server.pr_of(r); self.settle(); server.pr_of(str(d)); self.settle(); self.assertEqual(len(self.calls), 1)

    def test_base_branch_has_no_chip(self):
        r = repo(None); server.pr_of(r); self.settle(); self.assertIsNone(server.pr_of(r)); self.assertEqual(self.calls, [])

    def test_not_a_repo_or_detached(self):
        d = tempfile.mkdtemp(dir=TMP); server.pr_of(d); self.settle(); self.assertIsNone(server.pr_of(d))
        r = repo(); sh(r, "checkout", "-q", "--detach"); server.pr_of(r); self.settle(); self.assertIsNone(server.pr_of(r)); self.assertEqual(self.calls, [])

    def test_no_gh(self):
        server.GH = None; r = repo(); self.assertIsNone(server.pr_of(r)); self.settle(); self.assertEqual(self.calls, []); self.assertEqual(server._PRC, {})

    def test_bad_cwd(self):
        for c in ("", None, "/nope/not/here"): self.assertIsNone(server.pr_of(c))
        self.assertEqual(self.calls, [])

    def entry(self, r): return server._PRB[(r, "feat")]
    def test_failed_run_keeps_the_old_answer_and_retries_soon(self):
        r = repo(); P = {"number": 1, "url": "u", "state": "open", "checks": "pending"}; self.ans = (P, 60); server.pr_of(r); self.settle()
        self.entry(r)["at"] -= 100; self.ans = (False, 60); server.pr_of(r); self.settle()
        self.assertEqual(server.pr_of(r), P); self.assertLess(self.entry(r)["ttl"], 70); self.assertFalse(self.entry(r)["busy"])
        self.entry(r)["at"] -= 100; self.ans = (None, 300); server.pr_of(r); self.settle()  # a real "no pull request" does clear it
        self.assertIsNone(server.pr_of(r))

    def test_ttl_is_staggered(self):
        self.ans = (None, 300); ts = set()
        for _ in range(6):
            r = repo(); server.pr_of(r); self.settle(); ts.add(self.entry(r)["ttl"] if (r, "feat") in server._PRB else 0)
        self.assertGreater(len(ts), 1); self.assertTrue(all(255 <= t <= 345 for t in ts))

    def test_busy_cleared_when_the_job_fails(self):
        r = repo(); server.pr_fetch = lambda *a: 1 / 0; server.pr_of(r); self.settle()
        self.assertFalse(server._PRC[r]["busy"]); self.assertFalse(self.entry(r)["busy"])
        orig = server.git
        try:
            server.git = lambda *a, **k: 1 / 0; server._PRC[r]["at"] -= 100; server.pr_of(r); self.settle()
        finally: server.git = orig
        self.assertFalse(server._PRC[r]["busy"])

    def test_old_entries_are_pruned_and_numeric_branches_skipped(self):
        r = repo(); server.pr_of(r); self.settle()
        for d in (server._PRC, server._PRB):
            for v in d.values(): v["seen"] -= 700
        r2 = repo("123"); server.pr_of(r2); self.settle()
        self.assertNotIn(r, server._PRC); self.assertNotIn((r, "feat"), server._PRB)
        self.assertIsNone(server._PRC[r2]["key"]); self.assertEqual(self.calls, [(r, "feat")])

    def test_worktree_chat(self):
        r = repo(None); wt = f"{r}/.claude/worktrees/w"; sh(r, "worktree", "add", "-q", "-b", "worktree-w", wt)
        self.ans = ({"number": 9, "url": "u", "state": "draft", "checks": "none"}, 300); server.pr_of(wt); self.settle()
        self.assertEqual(server.pr_of(wt)["number"], 9); self.assertEqual(self.calls[0][1], "worktree-w")

class Push(unittest.TestCase):
    def setUp(self):
        self.orig = (server.chats, server.push_all, server.push_subs, server.last_reply, server.kick_catchup)
        self.pushed = []
        server.push_all = lambda msg, skip=(): self.pushed.append(msg) or []
        server.push_subs = lambda: [{"x": 1}]; server.kick_catchup = lambda s: None
        server.WATCH.clear(); server.VIEW.clear()
        self.chat = {"pane": "t.1", "cwd": "/x", "working": False, "session": "sid1", "state": None, "menu": None, "title": "T", "name": "n", "pr": None}
        server.chats = lambda: [self.chat]
    def tearDown(self): server.chats, server.push_all, server.push_subs, server.last_reply, server.kick_catchup = self.orig; server.WATCH.clear()
    def checks(self, c): self.chat["pr"] = {"number": 123, "url": "u", "state": "open", "checks": c}; server.watch_once()

    def test_pending_to_failing_pushes_once(self):
        self.checks("pending"); self.checks("pending"); self.assertEqual(self.pushed, [])
        self.checks("failing"); self.assertEqual([p["body"] for p in self.pushed], ["CI failed on #123"])
        self.assertEqual(self.pushed[0]["title"], "T"); self.assertEqual(self.pushed[0]["pane"], "t.1")
        self.checks("failing"); self.assertEqual(len(self.pushed), 1)

    def test_ci_push_is_its_own_push_beside_needs(self):
        self.checks("pending")
        self.chat["menu"] = {"question": "Proceed?"}; self.checks("failing")
        self.assertEqual(sorted(p["body"] for p in self.pushed), ["CI failed on #123", "Needs you: Proceed?"])

    def test_other_changes_are_quiet(self):
        self.checks("pending"); self.checks("passing"); self.checks("failing"); self.checks("pending"); self.checks("none")
        self.assertEqual(self.pushed, [])

    def test_already_failing_at_first_sight_is_quiet(self):
        self.checks("failing"); self.checks("failing"); self.assertEqual(self.pushed, [])

    def test_pr_appearing_failing_is_quiet_and_no_pr_never_errors(self):
        server.watch_once(); self.checks("failing"); self.assertEqual(self.pushed, [])

if __name__ == "__main__": unittest.main()
