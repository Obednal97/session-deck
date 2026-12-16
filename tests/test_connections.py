"""Settings › Connections: rclaude's accounts (merge, order, remove, add a token), the headless sign-in runner (a real tmux on a test socket
running fake `claude` and `codex` scripts) and the Codex card. Nothing here reaches the real rclaude, claude, codex, Keychain or tmux servers."""
import json, os, re, socket, subprocess, sys, tempfile, threading, time, unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckconntest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_AIVA_SOCKET=f"{TMP}/no-aiva.sock", DECK_AIVA_KEY=f"{TMP}/no-deck.key", DECK_AIVA_LOCATION_SECRET_FILE=f"{TMP}/no-location.secret",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's

BIN, LOG = Path(TMP, "bin"), Path(TMP, "log")
TOKEN = "sk-ant-oat01-" + "Ab3_-" * 12 + "Zz9" * 12  # printed across two lines by the fake setup-token
SOCK = "deckauthtest"

def script(name, body):
    p = BIN / name; p.write_text("#!/bin/bash\n" + body); p.chmod(0o755); return str(p)

# rclaude: records each call's argv (one JSON line) and stdin; the accounts list, status table and exit codes come from files under LOG
RCLAUDE = f"""L={LOG}
python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@" >> $L/rclaude.argv
case "$1" in
  accounts) cat $L/accounts.json; exit $(cat $L/accounts.rc 2>/dev/null || echo 0);;
  status) cat $L/status.txt;;
  models) echo '{{}}';;
  add-token) cat > $L/rclaude.stdin; exit $(cat $L/add.rc 2>/dev/null || echo 0);;
  remove|order) [ -f $L/$1.msg ] && cat $L/$1.msg >&2; exit $(cat $L/$1.rc 2>/dev/null || echo 0);;
  init) [ -f $L/init.msg ] && {{ cat $L/init.msg >&2; exit 2; }}; mv $L/init.json $L/accounts.json; rm -f $L/accounts.rc; echo Created;;
esac
"""
CLAUDE = f"""L={LOG}
if [ "$1 $2" = "auth status" ]; then
  [ -z "${{CLAUDE_CONFIG_DIR+x}}" ] && {{ echo '{{"loggedIn": true, "email": "default@example.com"}}'; exit 0; }}
  [ -f "$CLAUDE_CONFIG_DIR/in" ] && echo '{{"loggedIn": true, "authMethod": "claude.ai", "email": "main@example.com"}}' || echo '{{"loggedIn": false}}'; exit 0
fi
echo "${{CLAUDE_CONFIG_DIR-UNSET}}" > $L/claude.cfg; [ -d "$CLAUDE_CONFIG_DIR" ] && echo yes > $L/claude.cfgexists
if [ "$1 $2" = "auth login" ]; then
  echo "Opening browser to sign in…"; echo "If the browser didn't open, visit:"
  echo "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=$(printf 'x%.0s' {{1..300}})"
  printf "Paste code here if prompted > "; read code; echo "$code" > $L/claude.code
  [ "$code" = "good-code#1;" ] && {{ echo "Login successful."; exit 0; }}
  echo "OAuth error: Invalid code"; exit 1
fi
if [ "$1" = "setup-token" ]; then
  echo " Claude Code"; echo; echo "Browser didn't open? Use the URL below to sign in (c to copy)"; echo
  echo "https://claude.com/cai/oauth/authorize?code=true&client_id=abc&response_type=code&scope=user%3Ainfer"
  echo "ence&state=xyz"; echo; echo "Paste code here if prompted"; printf " > "; read code; echo "$code" > $L/claude.code
  [ "$code" = "fail" ] && {{ echo "OAuth error: Invalid code"; echo "Press Enter to retry."; sleep 30; }}
  [ "$code" = "die" ] && {{ echo "Something on screen the page must not get"; exit 1; }}
  echo; echo "✓ Long-lived authentication token created successfully!"; echo
  t={TOKEN}; echo "${{t:0:72}}"; echo "${{t:72}}"; echo; echo "Store this token securely."
  sleep 30
fi
"""
CODEX = f"""L={LOG}
pwd > $L/codex.cwd
case "$1 $2" in
  "login status") [ -f $L/codex.on ] && {{ echo "Logged in using ChatGPT"; exit 0; }}; echo "Not logged in"; exit 1;;
  "logout ") rm -f $L/codex.on; echo "Successfully logged out"; exit 0;;
  "login --device-auth")
    echo "Follow these steps to sign in with ChatGPT using device code authorization:"; echo
    echo "1. Open this link in your browser and sign in to your account"; echo "   https://auth.openai.com/codex/device"; echo
    echo "2. Enter this one-time code (expires in 15 minutes)"; echo "   ABCD-12EFG"; echo
    while [ ! -f $L/codex.approve ]; do sleep 0.1; done
    [ "$(cat $L/codex.approve)" = no ] && {{ echo "Error logging in: device code expired"; exit 1; }}
    touch $L/codex.on; echo "Successfully logged in"; exit 0;;
esac
"""
STATUS = """#  ACCOUNT  STATUS     5H    WEEK  BLOCKED UNTIL  USAGE SEEN  SESSIONS  LOGIN
1  main     available  10%   12%   -              1m ago      3         main@example.com
2  spare    limited    100%  40%   Fri 04:00      22d ago     0         token
3  work     available  4%    72%   -              2d ago      0         token
"""

def accounts_json(cfg):
    return [{"name": "main", "auth": "login", "email": None, "config_dir": cfg, "token": None},
            {"name": "spare", "auth": "token", "email": "spare@example.com", "config_dir": None, "token": True},
            {"name": "work", "auth": "token", "email": None, "config_dir": None, "token": False}]

def serve():
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.H); threading.Thread(target=s.serve_forever, daemon=True).start(); return s

_SAVED = {}
def setUpModule():
    BIN.mkdir(); LOG.mkdir()
    o = {"TMUX_SOCKS": ["deckconntest"], "TMUXDIR": Path(TMP) / f"tmux-{os.getuid()}", "launchd_run": lambda *a, **k: None, "AUTH_SOCK": SOCK, "AUTH_TICK": 0.1,
         "AIVA_SOCK": os.environ["DECK_AIVA_SOCKET"], "AIVA_KEY": Path(os.environ["DECK_AIVA_KEY"]), "AIVA_LOC_SECRET": Path(os.environ["DECK_AIVA_LOCATION_SECRET_FILE"]),
         "UPL": Path(TMP, "uploads"), "PUSH_FILE": Path(TMP, "push.json"), "RMIR": Path(TMP, "remote"), "FOLDERS": Path(TMP),
         "ENGINES": {"claude": (script("claude", CLAUDE), "Claude", ""), "rotate": (script("rclaude", RCLAUDE), "Claude Rotate", ""), "codex": (script("codex", CODEX), "Codex", "")}}
    _SAVED.update({k: getattr(server, k) for k in o}); [setattr(server, k, v) for k, v in o.items()]
def tearDownModule():
    for s in (SOCK, "deckconntest"): subprocess.run(["tmux", "-L", s, "kill-server"], capture_output=True)
    [setattr(server, k, v) for k, v in _SAVED.items()]

class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = serve(); cls.addClassCleanup(lambda: (cls.srv.shutdown(), cls.srv.server_close()))
        cls.port = server.PORT; server.PORT = cls.srv.server_address[1]; cls.addClassCleanup(lambda: setattr(server, "PORT", cls.port))
    def setUp(self):
        for f in LOG.iterdir(): f.unlink()
        self.cfg = Path(tempfile.mkdtemp(dir=TMP)); (self.cfg / "in").touch()
        (LOG / "accounts.json").write_text(json.dumps(accounts_json(str(self.cfg)))); (LOG / "status.txt").write_text(STATUS)
        server.HITS.clear(); server.acc_fresh(); server._cdx[:] = [0, None]
        for k in list(server.FLOWS): server.flow_cancel(k)
        self.engines = dict(server.ENGINES); self.addCleanup(lambda: setattr(server, "ENGINES", self.engines))
    def tearDown(self):
        for k in list(server.FLOWS): server.flow_cancel(k)
    def req(self, path, body=None, token=True, origin=True):
        b = json.dumps(body).encode() if body is not None else b""
        h = [f"{'POST' if body is not None else 'GET'} {path} HTTP/1.1", "Host: 127.0.0.1", f"Content-Length: {len(b)}"] + (["X-Deck-Token: " + server.TOK] if token else []) \
            + (["Content-Type: application/json"] + (["Sec-Fetch-Site: same-origin"] if origin else ["Sec-Fetch-Site: cross-site"]) if body is not None else [])
        with socket.create_connection(self.srv.server_address, timeout=20) as c:
            c.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + b); buf = b""
            while d := c.recv(65536): buf += d
        head, _, out = buf.partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(out or b"null")
    def calls(self): return [json.loads(l) for l in (LOG / "rclaude.argv").read_text().splitlines()] if (LOG / "rclaude.argv").exists() else []
    def wait(self, kind, steps, t=10):
        end = time.time() + t
        while time.time() < end:
            c, d = self.req(f"/api/connections/{kind}/signin")
            if c == 200 and d["step"] in steps: return d
            time.sleep(0.1)
        self.fail(f"{kind} never reached {steps}: {self.req(f'/api/connections/{kind}/signin')}")
    def alive(self, sess): return subprocess.run(["tmux", "-L", SOCK, "has-session", "-t", f"={sess}"], capture_output=True).returncode == 0

class Accounts(Base):
    def test_merge(self):
        c, d = self.req("/api/connections/claude"); self.assertEqual(c, 200)
        a = d["accounts"]; self.assertEqual([x["name"] for x in a], ["main", "spare", "work"])
        self.assertEqual(a[0], {"name": "main", "auth": "login", "email": None, "token": None, "status": "available", "h5": "10%", "week": "12%", "until": None,
                                "models": None, "who": {"signedIn": True, "email": "main@example.com"}, "renew": True})
        self.assertEqual((a[1]["status"], a[1]["until"], a[1]["email"], a[1]["token"]), ("limited", "Fri 04:00", "spare@example.com", True))
        self.assertEqual((a[2]["token"], a[2]["h5"], a[2]["week"]), (False, "4%", "72%")); self.assertNotIn("who", a[2])
        self.assertNotIn("config_dir", json.dumps(d))
    def test_merge_default_profile(self):  # rclaude's null config_dir: the default profile, so CLAUDE_CONFIG_DIR is unset, never ~/.claude
        a = accounts_json(None); (LOG / "accounts.json").write_text(json.dumps(a))
        x = self.req("/api/connections/claude")[1]["accounts"][0]
        self.assertEqual((x["who"], x["renew"]), ({"signedIn": True, "email": "default@example.com"}, True))
    def test_config_error(self):
        (LOG / "accounts.json").write_text('{"error": "bad config"}'); (LOG / "accounts.rc").write_text("2")
        c, d = self.req("/api/connections/claude"); self.assertEqual(c, 200); self.assertIn("couldn't list", d["error"])
    def test_first_run_setup(self):  # no accounts.json yet: the card offers to set Claude Rotate up on the account signed in here
        (LOG / "accounts.json").write_text('{"error": "no config at /x/accounts.json", "missing": true}'); (LOG / "accounts.rc").write_text("2")
        (LOG / "init.json").write_text(json.dumps(accounts_json(None)[:1]))
        self.assertEqual(self.req("/api/connections/claude"), (200, {"setup": True}))
        self.assertEqual(self.calls(), [["accounts", "--json"]])  # one call tells both
        self.assertEqual(self.req("/api/connections/claude/setup", {}), (200, {"ok": True}))
        self.assertIn(["init"], self.calls())
        c, d = self.req("/api/connections/claude"); self.assertEqual((c, [a["name"] for a in d["accounts"]]), (200, ["main"]))
    def test_first_run_setup_refused(self):
        (LOG / "init.msg").write_text("rclaude: /x/accounts.json already exists; nothing was changed\n")
        c, d = self.req("/api/connections/claude/setup", {}); self.assertEqual(c, 409); self.assertIn("already exists", d["error"])
        self.assertEqual(self.req("/api/connections/claude/setup", {}, origin=False)[0], 403)
        server.ENGINES = {k: v for k, v in self.engines.items() if k != "rotate"}
        n = len(self.calls()); self.assertEqual(self.req("/api/connections/claude/setup", {})[0], 404); self.assertEqual(len(self.calls()), n)
    def test_order(self):
        server.accounts(); self.assertIsNotNone(server._acc[1])
        c, d = self.req("/api/connections/claude/order", {"names": ["work", "main", "spare"]}); self.assertEqual((c, d), (200, {"ok": True}))
        self.assertEqual(self.calls()[-1], ["order", "work", "main", "spare"]); self.assertEqual(server._acc[0], 0)  # cache cleared
        (LOG / "order.rc").write_text("2")
        self.assertEqual(self.req("/api/connections/claude/order", {"names": ["work", "main"]})[0], 409)
    def test_order_validation(self):
        for bad in (["main", "main"], ["main; rm -rf ~"], ["-x", "main"], [], "main", [1], ["a b"]):
            n = len(self.calls()); self.assertEqual(self.req("/api/connections/claude/order", {"names": bad})[0], 400, bad); self.assertEqual(len(self.calls()), n)
    def test_remove(self):
        c, d = self.req("/api/connections/claude/remove", {"name": "spare"}); self.assertEqual((c, d), (200, {"ok": True}))
        self.assertEqual(self.calls()[-1], ["remove", "spare"])
        self.assertEqual(self.req("/api/connections/claude/remove", {"name": "main"})[0], 404)  # the login tier: not from here
        self.assertEqual(self.req("/api/connections/claude/remove", {"name": "nobody"})[0], 404)
        self.assertEqual(self.req("/api/connections/claude/remove", {"name": "-rf"})[0], 400)
        self.assertNotIn(["remove", "main"], self.calls())
        (LOG / "remove.rc").write_text("1"); (LOG / "remove.msg").write_text("Removed spare, but its token couldn't be deleted from the Keychain\n")
        c, d = self.req("/api/connections/claude/remove", {"name": "spare"}); self.assertEqual(c, 409); self.assertIn("couldn't be deleted", d["error"])
    def test_needs_same_origin_and_token(self):
        self.assertEqual(self.req("/api/connections/claude/order", {"names": ["main"]}, origin=False)[0], 403)
        self.assertEqual(self.req("/api/connections/claude", token=False)[0], 401)
        self.assertEqual(self.req("/api/connections/codex/signin", token=False)[0], 401)
        self.assertEqual(self.req("/api/connections/codex/signin", {}, token=False)[0], 401)
        self.assertEqual(self.req("/api/auth/codex"), (404, {"ts": False}))  # /api/auth/ is only the passkey routes again
        self.assertEqual(self.req("/api/auth/state", token=False), (200, {"ts": False}))
    def test_hidden_without_engine(self):
        server.ENGINES = {k: v for k, v in self.engines.items() if k != "rotate"}
        self.assertEqual(self.req("/api/connections/claude")[0], 404)
        self.assertEqual(self.req("/api/connections/claude/order", {"names": ["main"]})[0], 404)
        self.assertEqual(self.req("/api/connections/claude-token/signin", {"name": "x"})[0], 404)
        self.assertEqual(self.req("/api/connections/claude-login/signin", {})[0], 404)
        self.assertEqual([e["id"] for e in self.req("/api/config")[1]["engines"]], ["claude", "codex"])
        server.ENGINES = {k: v for k, v in self.engines.items() if k != "codex"}
        self.assertEqual(self.req("/api/connections/codex")[0], 404); self.assertEqual(self.req("/api/connections/codex/signin", {})[0], 404)
        self.assertEqual(self.req("/api/connections/codex/logout", {})[0], 404)
        server.ENGINES = {**self.engines, "rotate": (str(BIN / "missing"), "", "")}  # listed, but not installed
        self.assertEqual(self.req("/api/connections/claude")[0], 404)
        self.assertEqual(self.calls(), [])

class Screens(unittest.TestCase):
    def test_url_hosts(self):
        for kind, url, ok in (("claude-login", "https://claude.ai/oauth/authorize?x=1", True), ("claude-login", "https://claude.ai.evil.com/oauth", False),
                              ("claude-login", "https://evil.com/?https://claude.ai/", False), ("claude-token", "https://platform.claude.com/oauth/authorize", True),
                              ("codex", "https://auth.openai.com/codex/device", True), ("codex", "https://chatgpt.com/device", True),
                              ("codex", "https://auth.openai.com.evil.io/device", False), ("codex", "https://claude.ai/oauth", False), ("claude-login", "https://auth.openai.com/x", False)):
            d = server.auth_screen(kind, f"visit:\n{url}\n\nPaste code here if prompted >")
            self.assertEqual(d["url"], url if ok else None, (kind, url))
    def test_wrapped_link_joined(self):
        d = server.auth_screen("claude-token", "Browser didn't open?\n\nhttps://claude.com/oauth/authorize?a=1&b=\n2&c=3\n\nPaste code here if prompted\n >\n\n")
        self.assertEqual((d["step"], d["url"]), ("code", "https://claude.com/oauth/authorize?a=1&b=2&c=3"))
        d = server.auth_screen("claude-login", "https://claude.ai/oauth/authorize?a=1\nb <script>\nPaste code here if prompted >")
        self.assertEqual(d["url"], "https://claude.ai/oauth/authorize?a=1")
    def test_steps(self):
        S = server.auth_screen
        self.assertEqual(S("claude-login", "Opening browser to sign in…")["step"], "working")
        self.assertEqual(S("claude-login", "https://claude.ai/x\nPaste code here if prompted > abc")["step"], "working")  # typed, not yet sent
        self.assertEqual(S("claude-login", "https://claude.ai/x\nPaste code here if prompted > abc\nLogin successful.")["step"], "done")
        self.assertEqual(S("claude-login", "https://claude.ai/x\nPaste code here if prompted > abc", dead=True, status=0)["step"], "done")
        e = S("claude-login", "Paste code here if prompted > abc\nOAuth error: Invalid code\n", dead=True, status=1)
        self.assertEqual((e["step"], e["text"]), ("error", "OAuth error: Invalid code"))
        e = S("claude-token", "Paste code here if prompted\n > x\nOAuth error: Invalid code\nPress Enter to retry.")
        self.assertEqual(e["step"], "error")
        c = S("codex", "1. Open this link\n   https://auth.openai.com/codex/device\n\n2. Enter this one-time code\n   ABCD-12EFG\n")
        self.assertEqual((c["step"], c["url"], c["code"]), ("link", "https://auth.openai.com/codex/device", "ABCD-12EFG"))
        self.assertEqual(S("codex", "https://auth.openai.com/codex/device\nABCD-12EFG\nSuccessfully logged in")["step"], "done")
        self.assertEqual(S("codex", "boom", dead=True, status=1)["step"], "error")
    def test_token_only_once_whole(self):
        a, b = TOKEN[:72], TOKEN[72:]
        self.assertNotIn("token", server.auth_screen("claude-token", f"Created!\n\n{a}\n"))  # may still be printing
        self.assertNotIn("token", server.auth_screen("claude-token", f"Created!\n\n{a}\n{b}\n"))
        self.assertEqual(server.auth_screen("claude-token", f"Created!\n\n{a}\n{b}\n\nStore this token securely.\n")["token"], TOKEN)
        self.assertEqual(server.auth_screen("claude-token", f"{a}\n{b}", dead=True, status=0)["token"], TOKEN)
        e = server.auth_screen("claude-token", f"Error: {TOKEN[:30]}", dead=True, status=1); self.assertNotIn("sk-ant", json.dumps(e))
        for scr in ("Error: something", "OAuth error: x\nPress Enter to retry.", "whatever"):
            e = server.auth_screen("claude-token", scr, dead=True, status=1); self.assertEqual(e["text"], "The sign-in stopped without a token.")

class Runner(Base):
    def test_claude_login(self):
        c, d = self.req("/api/connections/claude-login/signin", {}); self.assertEqual((c, d), (200, {"ok": True}))
        d = self.wait("claude-login", {"code"}); self.assertEqual(d["url"], "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=" + "x" * 300)  # wider than the screen
        self.assertIsNone(d["code"])
        self.assertEqual((LOG / "claude.cfg").read_text().strip(), str(self.cfg))  # the login tier's own profile
        for bad in ("", "a\x1b[2J", "x" * 501, "é", None, 5):
            self.assertEqual(self.req("/api/connections/claude-login/signin/code", {"code": bad})[0], 400, bad)
        sess = server.FLOWS["claude-login"]["sess"]
        self.assertEqual(self.req("/api/connections/claude-login/signin/code", {"code": " good-code#1; "}), (200, {"ok": True}))
        self.wait("claude-login", {"done"}); self.assertEqual((LOG / "claude.code").read_text().strip(), "good-code#1;")  # a trailing ";" survives (tmux would read it as a separator)
        self.assertFalse(self.alive(sess))
        self.assertEqual(self.req("/api/connections/claude-login/signin/code", {"code": "again"})[0], 409)  # not asking any more
    def test_claude_login_default_profile(self):
        (LOG / "accounts.json").write_text(json.dumps(accounts_json(None)))
        self.assertEqual(self.req("/api/connections/claude-login/signin", {})[0], 200); self.wait("claude-login", {"code"})
        self.assertEqual((LOG / "claude.cfg").read_text().strip(), "UNSET")  # though the deck's own environment (and tmux's) sets one
    def test_watcher_error_cleans_up(self):
        real = server.auth_screen; self.addCleanup(setattr, server, "auth_screen", real)
        def boom(*a, **k): raise RuntimeError("parser broke")
        server.auth_screen = boom
        self.assertEqual(self.req("/api/connections/claude-token/signin", {"name": "x1"})[0], 200)
        f = server.FLOWS["claude-token"]; d = self.wait("claude-token", {"error"})
        self.assertEqual(d["text"], "The sign-in stopped."); self.assertFalse(self.alive(f["sess"])); self.assertFalse(os.path.exists(f["tmp"]))
    def test_start_timeout_cleans_up(self):
        real = server.tmux_new; self.addCleanup(setattr, server, "tmux_new", real)
        def slow(*a, **k): raise subprocess.TimeoutExpired("tmux", 8)
        server.tmux_new = slow
        before = set(Path(tempfile.gettempdir()).glob(server.AUTH_SOCK + "-token.*"))
        self.assertEqual(self.req("/api/connections/claude-token/signin", {"name": "x1"})[0], 500)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob(server.AUTH_SOCK + "-token.*")), before); self.assertNotIn("claude-token", server.FLOWS)
        server.tmux_new = real; self.assertEqual(self.req("/api/connections/claude-token/signin", {"name": "x1"})[0], 200)  # not left blocked
    def test_setup_token_ends_without_token(self):
        self.req("/api/connections/claude-token/signin", {"name": "x1"}); self.wait("claude-token", {"code"})
        self.req("/api/connections/claude-token/signin/code", {"code": "die"})
        self.assertEqual(self.wait("claude-token", {"error"})["text"], "The sign-in stopped without a token.")
    def test_claude_login_error(self):
        self.req("/api/connections/claude-login/signin", {}); self.wait("claude-login", {"code"})
        self.req("/api/connections/claude-login/signin/code", {"code": "wrong"})
        d = self.wait("claude-login", {"error"}); self.assertEqual(d["text"], "OAuth error: Invalid code")
    def test_setup_token(self):
        c, _ = self.req("/api/connections/claude-token/signin", {"name": "new@example.com", "email": "new@example.com"}); self.assertEqual(c, 200)
        d = self.wait("claude-token", {"code"}); self.assertEqual(d["url"], "https://claude.com/cai/oauth/authorize?code=true&client_id=abc&response_type=code&scope=user%3Ainference&state=xyz")
        f = server.FLOWS["claude-token"]; sess, tmp = f["sess"], f["tmp"]
        self.assertEqual((LOG / "claude.cfg").read_text().strip(), tmp); self.assertTrue((LOG / "claude.cfgexists").exists())  # a fresh profile
        self.assertNotEqual(tmp, str(self.cfg))
        self.req("/api/connections/claude-token/signin/code", {"code": "abc"})
        d = self.wait("claude-token", {"done", "error"}); self.assertEqual(d["step"], "done", d)
        self.assertEqual((LOG / "rclaude.stdin").read_text().strip(), TOKEN)  # on stdin, whole
        self.assertIn(["add-token", "new@example.com", "--stdin", "--email", "new@example.com"], self.calls())
        self.assertNotIn(TOKEN[:20], (LOG / "rclaude.argv").read_text())  # never in argv
        self.assertNotIn("sk-ant", json.dumps(d)); self.assertNotIn("sk-ant", json.dumps(server.FLOWS["claude-token"]))
        self.assertFalse(self.alive(sess))  # killed while the fake was still running: no scrollback left
        self.assertFalse(os.path.exists(tmp))
    def test_setup_token_no_email_and_save_fails(self):
        (LOG / "add.rc").write_text("2")
        self.assertEqual(self.req("/api/connections/claude-token/signin", {"name": "spare2"})[0], 200)
        self.wait("claude-token", {"code"}); self.req("/api/connections/claude-token/signin/code", {"code": "abc"})
        d = self.wait("claude-token", {"done", "error"}); self.assertEqual(d["step"], "error")
        self.assertIn(["add-token", "spare2", "--stdin"], self.calls()); self.assertNotIn("sk-ant", json.dumps(d))
    def test_setup_token_validation(self):
        for b in ({}, {"name": "-x"}, {"name": "a b"}, {"name": "ok", "email": "no-at-sign"}, {"name": "ok", "email": "a@b"}, {"name": "x" * 65}):
            self.assertEqual(self.req("/api/connections/claude-token/signin", b)[0], 400, b)
        self.assertNotIn("claude-token", server.FLOWS)
    def test_one_flow_per_kind_and_cancel(self):
        self.assertEqual(self.req("/api/connections/codex/signin", {})[0], 200)
        self.assertEqual(self.req("/api/connections/codex/signin", {})[0], 409)
        self.assertEqual(self.req("/api/connections/claude-login/signin", {})[0], 200)  # another kind may run alongside
        sess = server.FLOWS["codex"]["sess"]
        self.assertEqual(self.req("/api/connections/codex/signin/cancel", {}), (200, {"ok": True})); self.assertFalse(self.alive(sess))
        self.assertEqual(self.req("/api/connections/codex/signin")[0], 404)
        self.assertEqual(self.req("/api/connections/codex/signin", {})[0], 200)
    def test_start_is_rate_limited(self):
        for i in range(10): self.req("/api/connections/codex/signin", {}); self.req("/api/connections/codex/signin/cancel", {})
        self.assertEqual(self.req("/api/connections/codex/signin", {})[0], 429)
    def test_expiry(self):
        server.AUTH_TTL = 1; self.addCleanup(setattr, server, "AUTH_TTL", 600)
        self.req("/api/connections/codex/signin", {}); sess = server.FLOWS["codex"]["sess"]
        d = self.wait("codex", {"error"}, 5); self.assertIn("timed out", d["text"]); self.assertFalse(self.alive(sess))
    def test_hidden_from_chat_lists(self):
        self.req("/api/connections/codex/signin", {}); self.wait("codex", {"link"})
        self.assertNotIn(SOCK, server.sockets())
        subprocess.run(["tmux", "-L", "deck-auth-9999", "new-session", "-d", "sleep 30"]); self.addCleanup(subprocess.run, ["tmux", "-L", "deck-auth-9999", "kill-server"])
        self.assertNotIn("deck-auth-9999", server.sockets())  # another deck's sign-ins neither
        self.assertRegex(_SAVED["AUTH_SOCK"], r"^deck-auth-\d+$")  # one per deck, so one deck's start-up can't kill another's
        self.assertFalse(any(s["engine"] == "codex" for s in server._live_sessions()))

class Codex(Base):
    def test_status_login_logout(self):
        server._cdx[:] = [time.time(), {"h5": 12.0, "week": 40.0, "plan": "plus", "h5_reset": 1, "week_reset": 2}]
        self.assertEqual(self.req("/api/connections/codex"), (200, {"connected": False, "plan": None, "usage": None}))
        self.req("/api/connections/codex/signin", {}); d = self.wait("codex", {"link"})
        self.assertEqual((d["url"], d["code"]), ("https://auth.openai.com/codex/device", "ABCD-12EFG"))
        (LOG / "codex.approve").write_text("yes"); self.wait("codex", {"done"})
        server._cdx[:] = [time.time(), {"h5": 12.0, "week": 40.0, "plan": "plus", "h5_reset": 1, "week_reset": 2}]
        c, d = self.req("/api/connections/codex"); self.assertEqual((c, d["connected"], d["plan"], d["usage"]["week"]), (200, True, "plus", 40.0))
        self.assertEqual(self.req("/api/connections/codex/logout", {}), (200, {"ok": True}))
        self.assertFalse(self.req("/api/connections/codex")[1]["connected"])
    def test_runs_in_home(self):  # never the deck's own folder: codex reads config from the folder it runs in, and another account may not be able to
        self.req("/api/connections/codex"); self.assertEqual((LOG / "codex.cwd").read_text().strip(), os.path.realpath(server.HOME))
        self.req("/api/connections/codex/signin", {}); self.wait("codex", {"link"}); self.assertEqual((LOG / "codex.cwd").read_text().strip(), os.path.realpath(server.HOME))
    def test_device_flow_error(self):
        self.req("/api/connections/codex/signin", {}); self.wait("codex", {"link"})
        (LOG / "codex.approve").write_text("no"); d = self.wait("codex", {"error"}); self.assertIn("expired", d["text"])

if __name__ == "__main__": unittest.main()
