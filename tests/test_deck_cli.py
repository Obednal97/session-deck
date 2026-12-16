"""bin/deck against server.H on a free port, with a temp DECK_SECRETS; the chat list is patched, nothing starts."""
import json, os, socket, subprocess, sys, tempfile, threading, time, unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_DRYRUN="1", DECK_FOLDERS=TMP,
                  DECK_TMUX_SOCKET="deckclitest", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude", DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server
server.TMUX_SOCKS, server.TMUXDIR, server.launchd_run = ["deckclitest"], Path(TMP) / f"tmux-{os.getuid()}", lambda *a, **k: None
DECK = str(ROOT / "bin" / "deck")

def chat(pane, title, **kw):
    return {"pane": pane, "session": kw.pop("session", "00000000-0000-0000-0000-00000000000" + pane[-1]), "title": title, "name": "", "cwd": "/tmp/proj", "engine": "claude",
            "working": False, "state": "idle", "menu": None, "wt": None, **kw}

SENT = []
CHATS = [chat("ssh.1", "Write release notes", wt={"name": "rel", "branch": "claude/rel", "base": "main"}), chat("ssh.2", "Fix the login bug")]

class DeckCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = ThreadingHTTPServer(("127.0.0.1", 0), server.H); threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.port = server.PORT = cls.http.server_address[1]  # own_origins() names the port
        server.live_sessions, server.remote_chats, server.proc_summary = lambda: CHATS, lambda: [], lambda: {}
        server.deliver = lambda pane, text, imgs=(): SENT.append((pane, text))  # no tmux: record what would be typed
        server.ssh_state = lambda: {"hosts": [], "terms": []}
    @classmethod
    def tearDownClass(cls): cls.http.shutdown()

    def deck(self, *a, port=None, secrets=TMP):
        return subprocess.run([sys.executable, DECK, *a], capture_output=True, text=True, timeout=30,
                              env={**os.environ, "DECK_POLL": "0.2", "DECK_SEEN_WAIT": "1.5", "DECK_CATCHUP_WAIT": "1", "DECK_PORT": str(port or self.port), "DECK_SECRETS": secrets})

    def test_list(self):
        r = self.deck("list"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Write release notes", r.stdout); self.assertIn("ssh.1", r.stdout); self.assertIn("ssh.2", r.stdout)
        j = json.loads(self.deck("list", "--json").stdout); self.assertEqual([c["pane"] for c in j], ["ssh.1", "ssh.2"])

    def test_no_server(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        r = self.deck("list", port=port); self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr, f"Session Deck isn't answering on 127.0.0.1:{port}.\n")

    def test_bad_token(self):
        d = tempfile.mkdtemp(); Path(d, "session-deck.json").write_text(json.dumps({"token": "wrong"}))
        r = self.deck("list", secrets=d); self.assertEqual(r.returncode, 1)
        self.assertIn(f"Session Deck refused the token in {d}/session-deck.json.", r.stderr)

    def test_title_prefix(self):
        r = self.deck("send", "Write rel", "hi"); self.assertEqual(r.returncode, 0, r.stderr + r.stdout); self.assertEqual(SENT[-1], ("ssh.1", "hi"))
        CHATS.append(chat("ssh.3", "Write the docs"))
        try:
            r = self.deck("send", "Write", "hi"); self.assertEqual(r.returncode, 1)
            self.assertIn("ssh.1", r.stderr); self.assertIn("ssh.3", r.stderr)
        finally: CHATS.pop()
        r = self.deck("send", "nothing like it", "hi"); self.assertEqual(r.returncode, 1)

    def test_wait_needs(self):
        CHATS.append(chat("ssh.4", "Asks", menu={"question": "Trust this folder?"}, state="waiting"))
        try: r = self.deck("wait", "ssh.4", "--timeout", "5"); self.assertEqual(r.returncode, 0, r.stderr)
        finally: CHATS.pop()

    def test_start(self):
        def fake(cwd, *a, **k): CHATS.append(chat("ssh.5", "New one")); return "ssh.5"
        old, server.start = server.start, fake
        try: r = self.deck("start", TMP, "do it", "--worktree")
        finally: server.start = old; CHATS[:] = [c for c in CHATS if c["pane"] != "ssh.5"]
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ssh.5"), r.stderr); self.assertEqual(SENT[-1], ("ssh.5", "do it"))

    def test_wait_sees_work_first(self):
        c = chat("ssh.6", "Busy soon"); CHATS.append(c)
        def run(): time.sleep(0.8); c["working"] = True; time.sleep(1.2); c["working"] = False
        threading.Thread(target=run, daemon=True).start(); t = time.time()
        try: r = self.deck("wait", "ssh.6", "--timeout", "20")
        finally: CHATS.remove(c)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertGreater(time.time() - t, 1.9)  # idle at first: not accepted until it has worked

    def test_wait_never_works(self):
        c = chat("ssh.6", "Quiet"); CHATS.append(c); t = time.time()
        try: r = self.deck("wait", "ssh.6", "--timeout", "20")
        finally: CHATS.remove(c)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertLess(time.time() - t, 8)

    def test_send_to_question(self):
        CHATS.append(chat("ssh.4", "Asks", menu={"question": "Trust?"}, state="waiting"))
        old, server.pane_screen = server.pane_screen, lambda p: {"menu": {"question": "Trust?"}, "login": None}
        try: r = self.deck("send", "ssh.4", "hi")
        finally: CHATS.pop(); server.pane_screen = old
        self.assertEqual((r.returncode, r.stderr), (1, "Claude is asking a question. Answer it first.\n"))

    def test_usage_and_help(self):
        self.assertEqual(self.deck("usage").returncode, 0)
        self.assertIn("catchup", self.deck("--help").stdout)

    def test_overseer_prompt(self): self.assertIn("deck command", server.siri_prompt("Deck"))

    def test_overseer_route(self):
        server.siri_pane = lambda: "ssh.9"
        import urllib.request
        rq = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/overseer", b"{}", {"X-Deck-Token": server.TOK, "Origin": f"http://127.0.0.1:{self.port}", "Content-Type": "application/json"})
        self.assertEqual(json.load(urllib.request.urlopen(rq)), {"pane": "ssh.9"})

if __name__ == "__main__": unittest.main()
