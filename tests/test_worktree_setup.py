"""Worktree setup: a repo's committed .deck/worktree.json copies ignored files, runs a setup command once and hands out a port block."""
import json, os, shutil, subprocess, sys, tempfile, time, unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckwttest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(TMUX_SOCKS=["deckwttest"], TMUXDIR=Path(TMP) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None,
    PREFS=Path(TMP, "prefs.json"), UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote"), WT_DIR=Path(TMP, "wt-setup")))

def sh(cwd, *a): return subprocess.run(["git", "-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", *a], capture_output=True, text=True, check=True).stdout

def repo(cfg=None, ignore=".env*\nsecret/\nnode_modules/\nconfig/local/\n"):
    """A repo with .gitignore and a committed .deck/worktree.json (cfg), and a worktree under .claude/worktrees: (root, worktree path)."""
    r = os.path.realpath(tempfile.mkdtemp(dir=TMP)); sh(r, "init", "-q", "-b", "main")
    Path(r, ".gitignore").write_text(ignore + ".claude/worktrees/\n"); Path(r, "a.txt").write_text("a")
    if cfg is not None: Path(r, ".deck").mkdir(); Path(r, ".deck/worktree.json").write_text(json.dumps(cfg))
    sh(r, "add", "-A"); sh(r, "commit", "-qm", "init")
    w = f"{r}/.claude/worktrees/feat"; sh(r, "worktree", "add", "-q", w, "-b", "worktree-feat")
    return r, os.path.realpath(w)

def wt(root, path): return {"path": path, "name": "feat", "root": root, "branch": "worktree-feat", "base": "main"}

def settle(w, secs=15):
    end = time.time() + secs
    while time.time() < end:
        v = server.wt_setup_of(w)
        if v and v["state"] != "running": return v
        time.sleep(0.05)
    raise AssertionError("setup never finished")

class Fresh(unittest.TestCase):
    def setUp(self): shutil.rmtree(server.WT_DIR, ignore_errors=True); server._WTS = None; server._WT_NO.clear(); self.t = server.WT_TIMEOUT
    def tearDown(self): server.WT_TIMEOUT = self.t

class Config(Fresh):
    def test_only_a_committed_file_counts(self):
        r, w = repo()
        Path(w, ".deck").mkdir(); Path(w, ".deck/worktree.json").write_text('{"setup": "true"}')  # there, but not committed
        self.assertIsNone(server.wt_config(w))
        sh(w, "add", ".deck/worktree.json"); sh(w, "commit", "-qm", "c")
        self.assertEqual(server.wt_config(w)["setup"], ["true"])

    def test_values_are_checked(self):
        r, w = repo({"copy": [".env*", "/etc/passwd", "../x", "a/../b", 5, ""], "setup": "npm ci --silent", "ports": 500})
        c = server.wt_config(w)
        self.assertEqual(c["copy"], [".env*"]); self.assertEqual(c["setup"], ["npm", "ci", "--silent"]); self.assertEqual(c["ports"], 100)
        r, w = repo({"setup": ["sh", "-c", "echo hi"], "ports": "x"})
        c = server.wt_config(w); self.assertEqual(c["setup"], ["sh", "-c", "echo hi"]); self.assertEqual(c["ports"], 0)

    def test_nothing_useful_or_broken_json_is_no_config(self):
        self.assertIsNone(server.wt_config(repo({"copy": [], "ports": 0})[1]))
        r, w = repo(); Path(w, ".deck").mkdir(); Path(w, ".deck/worktree.json").write_text("{nope"); sh(w, "add", "-A"); sh(w, "commit", "-qm", "x")
        self.assertIsNone(server.wt_config(w))

class Copy(Fresh):
    def go(self, globs, root_files):
        r, w = repo()
        for f, t in root_files.items(): Path(r, f).parent.mkdir(parents=True, exist_ok=True); Path(r, f).write_text(t)
        return r, w, server.wt_copy(r, w, globs)

    def test_ignored_files_matching_a_glob_are_copied(self):
        r, w, n = self.go([".env*"], {".env": "A=1", ".env.local": "B=2", "a2.txt": "x"})
        self.assertEqual(n, 2); self.assertEqual(Path(w, ".env").read_text(), "A=1"); self.assertEqual(Path(w, ".env.local").read_text(), "B=2")
        self.assertFalse(Path(w, "a2.txt").exists())

    def test_tracked_files_are_never_copied(self):
        r, w, n = self.go(["a.txt", ".gitignore"], {})
        self.assertEqual(n, 0)

    def test_never_overwrites(self):
        r, w = repo(); Path(r, ".env").write_text("main"); Path(w, ".env").write_text("mine")
        self.assertEqual(server.wt_copy(r, w, [".env"]), 0); self.assertEqual(Path(w, ".env").read_text(), "mine")

    def test_symlinks_are_not_followed(self):
        r, w = repo(); outside = Path(TMP, "outside.txt"); outside.write_text("secret"); os.symlink(outside, Path(r, ".env"))
        self.assertEqual(server.wt_copy(r, w, [".env*"]), 0); self.assertFalse(os.path.lexists(Path(w, ".env")))
        os.symlink(TMP, Path(r, "secret")); self.assertEqual(server.wt_copy(r, w, ["secret/*"]), 0)  # nor a linked folder

    def test_a_folder_that_is_ignored_whole_is_searched_when_the_glob_names_it(self):
        r, w, n = self.go(["config/local/*.json", "**/pkg.json"], {"config/local/x.json": "{}", "node_modules/m/pkg.json": "{}", "secret/pkg.json": "{}"})
        self.assertEqual(n, 1); self.assertTrue(Path(w, "config/local/x.json").exists())  # `**` alone doesn't dig into node_modules or any ignored folder
        self.assertFalse(Path(w, "node_modules").exists())

    def test_double_star_matches_any_depth(self):
        r, w = repo(); Path(r, "pkg/sub").mkdir(parents=True); Path(r, "pkg/.env").write_text("1"); Path(r, "pkg/sub/.env").write_text("2")
        self.assertEqual(server.wt_copy(r, w, ["**/.env"]), 2); self.assertEqual(Path(w, "pkg/sub/.env").read_text(), "2")

    def test_size_and_count_caps(self):
        r, w = repo(); Path(r, ".env.a").write_bytes(b"x" * 600); Path(r, ".env.b").write_bytes(b"x" * 600); Path(r, ".env.c").write_text("c")
        old = server.WT_COPY_BYTES; server.WT_COPY_BYTES = 1000
        try: n = server.wt_copy(r, w, [".env*"])
        finally: server.WT_COPY_BYTES = old
        self.assertEqual(n, 2); self.assertFalse(Path(w, ".env.b").exists())  # sorted by name: a, then b is over the cap and skipped, c still fits
        r, w = repo(); [Path(r, f".env{i}").write_text("x") for i in range(5)]
        old = server.WT_COPY_FILES; server.WT_COPY_FILES = 3
        try: self.assertEqual(server.wt_copy(r, w, [".env*"]), 3)
        finally: server.WT_COPY_FILES = old

class Setup(Fresh):
    def test_runs_once_with_a_log_and_the_ports(self):
        r, w = repo({"copy": [".env"], "setup": "sh -c 'echo ran >> ran.txt; echo port=$PORT base=$DECK_PORT_BASE; cat .env'", "ports": 3}); Path(r, ".env").write_text("A=1")
        v = settle(wt(r, w)); self.assertEqual(v["state"], "done"); self.assertEqual(v["copied"], 1)
        self.assertEqual(Path(w, "ran.txt").read_text(), "ran\n")
        self.assertEqual(v["ports"]["n"], 3); b = v["ports"]["base"]; self.assertTrue(41000 <= b < 49000)
        log = server.wt_info(w)["log"]; self.assertIn(f"port={b} base={b}", log); self.assertIn("A=1", log)
        for _ in range(3): server.wt_setup_of(wt(r, w))
        server._WTS = None  # a deck restart reads the record again and still doesn't repeat it
        server.wt_setup_of(wt(r, w)); time.sleep(.3); self.assertEqual(Path(w, "ran.txt").read_text(), "ran\n")

    def test_failure_is_recorded_with_its_log_and_not_retried(self):
        r, w = repo({"setup": "sh -c 'echo oops >&2; echo x >> n.txt; exit 3'"})
        v = settle(wt(r, w)); self.assertEqual(v["state"], "failed"); self.assertIn("3", v["why"])
        self.assertIn("oops", server.wt_info(w)["log"]); server.wt_setup_of(wt(r, w)); time.sleep(.3); self.assertEqual(Path(w, "n.txt").read_text(), "x\n")

    def test_missing_command_and_timeout_fail(self):
        r, w = repo({"setup": "definitely-not-a-command-here"}); v = settle(wt(r, w)); self.assertEqual(v["state"], "failed")
        r, w = repo({"setup": "sleep 30"}); server.WT_TIMEOUT = 1; t = time.time(); v = settle(wt(r, w))
        self.assertEqual(v["state"], "failed"); self.assertIn("1 s", v["why"]); self.assertLess(time.time() - t, 10)

    def test_no_shell_and_no_deck_secrets(self):
        r, w = repo({"setup": "echo hi; touch pwned"}); v = settle(wt(r, w)); self.assertEqual(v["state"], "done")
        self.assertFalse(Path(w, "pwned").exists()); self.assertIn("hi; touch pwned", server.wt_info(w)["log"])  # the words are arguments to echo
        os.environ["DECK_TESTSECRET"] = "hunter2"
        try: r, w = repo({"setup": "sh -c 'echo [${DECK_TESTSECRET}]'"}); settle(wt(r, w))
        finally: del os.environ["DECK_TESTSECRET"]
        self.assertIn("[]", server.wt_info(w)["log"])

    def test_no_config_does_nothing_and_records_nothing(self):
        r, w = repo(); self.assertIsNone(server.wt_setup_of(wt(r, w))); self.assertEqual(server.wt_state(), {})
        self.assertIsNone(server.wt_setup_of(None))

    def test_a_restart_during_setup_shows_failed(self):
        r, w = repo({"setup": "true"}); server.wt_state()[w] = {"state": "running", "at": time.time()}; server._wt_save()
        server._WTS = None; v = server.wt_setup_of(wt(r, w)); self.assertEqual(v["state"], "failed"); self.assertIn("restarted", v["why"])

class Ports(Fresh):
    def test_blocks_dont_overlap_are_stable_and_stay_out_of_git(self):
        a = repo({"ports": 10}); b = repo({"ports": 5})
        va, vb = settle(wt(*a)), settle(wt(*b))
        ra, rb = range(va["ports"]["base"], va["ports"]["base"] + 10), range(vb["ports"]["base"], vb["ports"]["base"] + 5)
        self.assertFalse(set(ra) & set(rb))
        server._WTS = None; self.assertEqual(server.wt_setup_of(wt(*a))["ports"], va["ports"])
        env = Path(a[1], ".deck/env").read_text(); self.assertIn(f"PORT={va['ports']['base']}", env); self.assertIn(f"DECK_PORT_BASE={va['ports']['base']}", env)
        self.assertEqual(sh(a[1], "status", "--porcelain").strip(), "")  # .deck/env is excluded

    def test_a_removed_worktrees_ports_are_reused(self):
        a = repo({"ports": 10}); va = settle(wt(*a)); sh(a[0], "worktree", "remove", "--force", a[1])
        b = repo({"ports": 10}); self.assertEqual(settle(wt(*b))["ports"]["base"], va["ports"]["base"])

    def test_no_ports_asked_none_given(self):
        v = settle(wt(*repo({"setup": "true"}))); self.assertIsNone(v["ports"])

if __name__ == "__main__": unittest.main()
