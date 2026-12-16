"""The OpenRouter engine: its models list, claude_args, engine detection, Connect OpenRouter (OAuth PKCE), usage and bin/claude-openrouter.
Every OpenRouter call goes through server.or_http, which these tests replace: nothing reaches openrouter.ai."""
import base64, hashlib, json, os, re, socket, stat, subprocess, sys, tempfile, threading, time, unittest, urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckaivatest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_AIVA_SOCKET=f"{TMP}/no-aiva.sock", DECK_AIVA_KEY=f"{TMP}/no-deck.key", DECK_AIVA_LOCATION_SECRET_FILE=f"{TMP}/no-location.secret",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server
# Never the real tmux servers or the real Aiva, even if another module imported server first: a chat a test starts (a Siri key that
# passed, /api/new) is `cat` in a throwaway tmux server under TMP, started from here, never through launchd. Set while this module runs
# and put back after, so other test modules loaded in the same run keep their own.
server.UPL, server.PUSH_FILE, server.RMIR, server.FOLDERS = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote"), Path(TMP)
_SAVED = {}
def setUpModule():
    o = {"TMUX_SOCKS": ["deckaivatest"], "TMUXDIR": Path(TMP) / f"tmux-{os.getuid()}", "launchd_run": lambda *a, **k: None,
         "AIVA_SOCK": os.environ["DECK_AIVA_SOCKET"], "AIVA_KEY": Path(os.environ["DECK_AIVA_KEY"]), "AIVA_LOC_SECRET": Path(os.environ["DECK_AIVA_LOCATION_SECRET_FILE"]),
         "UPL": Path(TMP, "uploads"), "PUSH_FILE": Path(TMP, "push.json"), "RMIR": Path(TMP, "remote"), "FOLDERS": Path(TMP)}
    _SAVED.update({k: getattr(server, k) for k in o}); [setattr(server, k, v) for k, v in o.items()]
def tearDownModule():
    subprocess.run(["tmux", "-L", "deckaivatest", "kill-server"], capture_output=True); [setattr(server, k, v) for k, v in _SAVED.items()]

ME, KEY = "me@example.com", "sk-or-v1-" + "a1" * 32
M = lambda i, name, p="0.000001", c="0.000002", ctx=128000: {"id": i, "name": name, "context_length": ctx, "pricing": {"prompt": p, "completion": c}}
MODELS = {"data": [M("z-ai/glm-5.4", "Z.ai: GLM 5.4", "0.0000014", "0.0000044"), M("anthropic/claude-opus-5.5", "Anthropic: Claude Opus 5.5"),
                   M("deepseek/deepseek-chat-v3.1", "DeepSeek: DeepSeek V3.1"), M("openrouter/auto", "Auto Router", "-1", "-1"),
                   M("Bad ID/With Spaces", "Bad"), M("qwen/qwen3-coder:free", "Qwen: Qwen3 Coder (free)", "0", "0")]}

class Fake:
    """Stands in for or_http: the answers per (method, url start), and every call made."""
    def __init__(self, routes): self.routes, self.calls = routes, []
    def __call__(self, method, url, body=None, key=None):
        self.calls.append((method, url, body, key))
        return next((v for (m, u), v in self.routes.items() if m == method and url.startswith(u)), (0, None))

def serve(ts=False):
    s = ThreadingHTTPServer(("127.0.0.1", 0), server.H); s.ts = ts; threading.Thread(target=s.serve_forever, daemon=True).start(); return s

class OpenRouter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loc, cls.ts = serve(), serve(True)
        saved = {n: getattr(server, n) for n in ("or_http", "ENGINES", "OR_ENV", "PORT")}
        cls.addClassCleanup(lambda: [setattr(server, n, v) for n, v in saved.items()])
        server.PORT = cls.loc.server_address[1]  # own_origins() names the port
    @classmethod
    def tearDownClass(cls):
        for s in (cls.loc, cls.ts): s.shutdown(); s.server_close()
    def setUp(self):
        server.HITS.clear(); server.OR_PENDING.clear(); server._orm[:] = [0, []]; server._oru[:] = [0, None]
        self.dir = Path(tempfile.mkdtemp(dir=TMP)); server.OR_ENV = self.dir / "openrouter.env"
        server.or_http = self.fake = Fake({("GET", server.OR_API + "/models"): (200, MODELS), ("GET", server.OR_API + "/key"): (200, {"data": {"usage": 1.25, "limit": 10, "limit_remaining": 8.75}}),
                                           ("POST", server.OR_API + "/auth/keys"): (200, {"key": KEY, "user_id": "u1"})})

    def req(self, path, srv=None, method="GET", body=b"", hdrs=(), host="127.0.0.1"):
        h = [f"{method} {path} HTTP/1.1", f"Host: {host}", f"Content-Length: {len(body)}", *hdrs]
        with socket.create_connection((srv or self.loc).server_address, timeout=5) as c:
            c.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + body); buf = b""
            while d := c.recv(65536): buf += d
        head, _, out = buf.partition(b"\r\n\r\n"); lines = head.decode("latin-1").split("\r\n")
        return int(lines[0].split()[1]), {k.lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}, out
    def api(self, path, body=None):  # the deck page on the local port: the token, and for a POST same-origin JSON
        hd = ("X-Deck-Token: " + server.TOK,) + (("Sec-Fetch-Site: same-origin", "Content-Type: application/json") if body is not None else ())
        code, _, out = self.req(path, method="POST" if body is not None else "GET", body=json.dumps(body).encode() if body is not None else b"", hdrs=hd)
        return code, json.loads(out or b"null")
    def begin(self):
        code, d = self.api("/api/openrouter/start", {}); self.assertEqual(code, 200)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(d["url"]).query); return d["url"], q, q["callback_url"][0].rsplit("/", 1)[1]
    def callback(self, state, code="the-code", srv=None):
        return self.req(f"/api/openrouter/callback/{state}?code={code}", srv or self.ts, hdrs=(f"Tailscale-User-Login: {ME}",), host="localhost")

    # models
    def test_models_parse_filter_sort(self):
        ms = server.openrouter_models()
        self.assertEqual([m["id"] for m in ms], ["deepseek/deepseek-chat-v3.1", "qwen/qwen3-coder:free", "z-ai/glm-5.4"])  # no anthropic/, no bad id, no negative price
        self.assertEqual(ms[-1], {"id": "z-ai/glm-5.4", "name": "Z.ai: GLM 5.4", "ctx": 128000, "in": 1.4, "out": 4.4})
        self.assertEqual(self.fake.calls[0][:2], ("GET", server.OR_API + "/models?supported_parameters=tools"))
        self.assertIsNone(self.fake.calls[0][3])  # public: no key sent
    def test_models_cached_and_kept_on_failure(self):
        server.openrouter_models(); server.openrouter_models(); self.assertEqual(len(self.fake.calls), 1)
        server._orm[0] = 0; self.fake.routes = {}  # an hour later OpenRouter is down: the last good list stays
        self.assertEqual(len(server.openrouter_models()), 3)
        self.assertEqual(len(server.openrouter_models()), 3); self.assertEqual(len(self.fake.calls), 2)  # and it doesn't ask again at once
    def test_models_route_and_default(self):
        code, d = self.api("/api/openrouter/models")
        self.assertEqual((code, len(d["models"]), d["default"]), (200, 3, "z-ai/glm-5.4"))
        self.assertEqual(self.req("/api/openrouter/models")[0], 401)  # needs the deck's token like any other route

    # claude_args
    def test_claude_args_openrouter(self):
        a = server.claude_args("openrouter", "bypass", "z-ai/glm-5.4", "high", "", None, False)
        self.assertIn("--model=z-ai/glm-5.4", a); self.assertFalse(any(x.startswith("--effort") for x in a))  # effort dropped
        self.assertIn("--model=qwen/qwen3-coder:free", server.claude_args("openrouter", "bypass", "qwen/qwen3-coder:free", "", "", None, False))
        self.assertIn("--model=z-ai/glm-5.4", server.claude_args("openrouter", "bypass", "", "", "", None, False))  # no model: the default, never a Claude model
        for bad in ("z-ai/glm-9", "anthropic/claude-opus-5.5", "opus", "Z-AI/GLM-5.4", "z-ai/glm-5.4 --x", "z-ai/glm-5.4/x"):
            self.assertIsNone(server.claude_args("openrouter", "bypass", bad, "", "", None, False), bad)
        for eng in ("claude", "rotate", "local"):
            self.assertIsNone(server.claude_args(eng, "bypass", "z-ai/glm-5.4", "", "", None, False), eng)
        self.assertIn("--model=opus", server.claude_args("claude", "bypass", "opus", "", "", None, False))
    def test_claude_args_openrouter_no_list(self):
        self.fake.routes = {}
        self.assertIsNone(server.claude_args("openrouter", "bypass", "z-ai/glm-5.4", "", "", None, False))

    def test_start_needs_connect(self):
        exe = self.dir / "claude-openrouter"; exe.write_text("#!/bin/sh\n"); exe.chmod(0o755)
        server.ENGINES = {**server.ENGINES, "openrouter": (str(exe), "OpenRouter", "")}
        home, socks = server.HOME, server.sockets; self.addCleanup(lambda: (setattr(server, "HOME", home), setattr(server, "sockets", socks)))
        server.HOME = Path(TMP).resolve().parent; cwd = str(Path(TMP).resolve())  # start() only takes folders under HOME
        def reached(): raise LookupError("would start")
        server.sockets = reached
        self.assertIsNone(server.start(cwd, "openrouter", None, model="z-ai/glm-5.4"))  # no key: nothing starts
        self.assertEqual(self.api("/api/new", {"cwd": cwd, "engine": "openrouter", "model": "z-ai/glm-5.4"})[0], 400)
        server.OR_ENV.write_text(f"OPENROUTER_API_KEY={KEY}\n")
        with self.assertRaises(LookupError): server.start(cwd, "openrouter", None, model="z-ai/glm-5.4")

    # engine detection and config
    def test_engine_of(self):
        env = "claude --model=z-ai/glm-5.4 PATH=/usr/bin ANTHROPIC_BASE_URL=https://openrouter.ai/api ANTHROPIC_AUTH_TOKEN=x"
        self.assertEqual(server.engine_of(env, True), "openrouter")  # before the rotate test
        self.assertEqual(server.engine_of("claude ANTHROPIC_BASE_URL=http://localhost:11434", False), "local")
        self.assertEqual(server.engine_of("claude PATH=/usr/bin", True), "rotate")
        self.assertEqual(server.engine_of("claude PATH=/usr/bin", False), "claude")
    def test_config_ready(self):
        exe = self.dir / "claude-openrouter"; exe.write_text("#!/bin/sh\n"); exe.chmod(0o755)
        server.ENGINES = {**server.ENGINES, "openrouter": (str(exe), "OpenRouter", "any model, pay as you go")}
        e = lambda: next(x for x in self.api("/api/config")[1]["engines"] if x["id"] == "openrouter")
        self.assertEqual((e()["label"], e()["ready"]), ("OpenRouter", False))
        server.OR_ENV.write_text(f"OPENROUTER_API_KEY={KEY}\n"); self.assertTrue(e()["ready"])
        self.assertNotIn("ready", next(x for x in self.api("/api/config")[1]["engines"] if x["id"] != "openrouter"))
        exe.unlink(); self.assertFalse(any(x["id"] == "openrouter" for x in self.api("/api/config")[1]["engines"]))  # not installed: not offered

    # Connect OpenRouter
    def test_start_url(self):
        url, q, state = self.begin()
        self.assertTrue(url.startswith("https://openrouter.ai/auth?"))
        self.assertEqual(q["callback_url"][0], server.ORIGIN + server.CK_PATH + "/api/openrouter/callback/" + state)
        self.assertEqual((q["code_challenge_method"], q["limit"]), (["S256"], ["10"]))
        ver = server.OR_PENDING[state][0]
        self.assertEqual(q["code_challenge"][0], base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).rstrip(b"=").decode())
        self.assertNotIn(ver, url)
        self.assertGreater(server.OR_PENDING[state][1], time.time() + 500)
        for _ in range(6): self.begin()
        self.assertEqual(len(server.OR_PENDING), 5)  # at most 5 waiting
        self.assertEqual(self.req("/api/openrouter/start", method="POST", body=b"{}", hdrs=("Sec-Fetch-Site: same-origin", "Content-Type: application/json"))[0], 401)
        self.assertEqual(self.req("/api/openrouter/start", method="POST", body=b"{}", hdrs=("X-Deck-Token: " + server.TOK, "Sec-Fetch-Site: cross-site", "Content-Type: application/json"))[0], 403)
    def test_callback_bad_expired_reused(self):
        self.assertEqual(self.callback("x" * 32)[0], 403)
        _, _, st = self.begin(); server.OR_PENDING[st] = (server.OR_PENDING[st][0], time.time() - 1)
        self.assertEqual(self.callback(st)[0], 403)
        _, _, st = self.begin()
        self.assertEqual(self.callback(st)[0], 200); server.OR_ENV.unlink()
        self.assertEqual(self.callback(st)[0], 403)  # one use
        self.assertFalse(server.OR_ENV.exists())
        self.assertEqual(sum(c[0] == "POST" for c in self.fake.calls), 1)  # only the good one was exchanged
    def test_callback_good(self):
        _, q, st = self.begin(); ver = server.OR_PENDING[st][0]
        code, h, out = self.callback(st, "abc123")
        self.assertEqual(code, 200); self.assertIn(b"OpenRouter is connected", out); self.assertNotIn(KEY.encode(), out); self.assertNotIn(b"abc123", out)
        self.assertTrue(h["content-security-policy"].startswith("default-src 'none'"))  # no script at all
        self.assertEqual(server.OR_ENV.read_text(), f"OPENROUTER_API_KEY={KEY}\n")
        self.assertEqual(stat.S_IMODE(server.OR_ENV.stat().st_mode), 0o600)
        self.assertEqual(self.fake.calls[-1], ("POST", server.OR_API + "/auth/keys", {"code": "abc123", "code_verifier": ver, "code_challenge_method": "S256"}, None))
        self.assertNotIn(st, server.OR_PENDING)
    def test_callback_bad_key_or_failure_writes_nothing(self):
        for ans in ((403, None), (200, {"key": "sk-or\nEVIL=1"}), (200, {})):
            self.fake.routes[("POST", server.OR_API + "/auth/keys")] = ans
            _, _, st = self.begin(); code, _, out = self.callback(st)
            self.assertEqual(code, 502); self.assertFalse(server.OR_ENV.exists()); self.assertNotIn(b"EVIL", out)
    def test_callback_needs_no_cookie_but_other_routes_do(self):
        _, _, st = self.begin()
        self.assertEqual(self.callback(st)[0], 200)  # no session cookie: the redirect from openrouter.ai never carries the SameSite=Strict one
        self.assertEqual(self.req("/api/openrouter/models", self.ts, hdrs=(f"Tailscale-User-Login: {ME}",), host="localhost")[0], 401)
        self.assertEqual(self.req("/api/config", self.ts, hdrs=(f"Tailscale-User-Login: {ME}",), host="localhost")[0], 401)
    def test_callback_rate_limited(self):
        codes = [self.callback("y" * 32)[0] for _ in range(25)]
        self.assertEqual(codes[0], 403); self.assertEqual(codes[-1], 429)
        _, _, st = self.begin()  # the local port keeps its own count, as the Siri route's
        self.assertEqual(self.req(f"/api/openrouter/callback/{st}?code=x")[0], 200)
    def test_stranger_keeps_owner_state(self):  # someone else's request can't burn the owner's sign-in
        _, _, st = self.begin()
        self.assertEqual(self.req(f"/api/openrouter/callback/{st}?code=x", self.ts, hdrs=("Tailscale-User-Login: stranger@example.com",), host="localhost")[0], 403)
        self.assertIn(st, server.OR_PENDING)
        self.assertEqual(self.callback(st)[0], 200)

    def test_disconnect(self):  # an empty file, not none: secrets-mount would link a removed one straight back, key and all
        server.OR_ENV.write_text(f"OPENROUTER_API_KEY={KEY}\n")
        self.assertEqual(self.api("/api/openrouter/disconnect", {}), (200, {"ok": True}))
        self.assertEqual(server.OR_ENV.read_text(), ""); self.assertEqual(stat.S_IMODE(server.OR_ENV.stat().st_mode), 0o600)
        self.assertEqual(self.api("/api/openrouter")[1], {"connected": False, "key": None})
        self.assertIsNone(server.openrouter_usage())
        self.assertEqual(self.api("/api/openrouter/disconnect", {})[0], 200)  # again: still fine

    # usage
    def test_usage(self):
        self.assertIsNone(server.openrouter_usage()); self.assertEqual(self.fake.calls, [])  # not connected: nothing asked
        server.OR_ENV.write_text(f"OPENROUTER_API_KEY={KEY}\n")
        self.assertEqual(server.openrouter_usage(), {"usage": 1.25, "limit": 10.0, "remaining": 8.75})
        self.assertEqual(self.fake.calls[-1], ("GET", server.OR_API + "/key", None, KEY))
        server.openrouter_usage(); self.assertEqual(len(self.fake.calls), 1)  # cached 60 s
        self.assertEqual(self.api("/api/usage")[1]["openrouter"]["usage"], 1.25)
        server._oru[0] = 0; self.fake.routes[("GET", server.OR_API + "/key")] = (200, {"data": {"usage": 3, "limit": None, "limit_remaining": None}})
        self.assertEqual(server.openrouter_usage(), {"usage": 3.0, "limit": None, "remaining": None})
        server._oru[0] = 0; self.fake.routes[("GET", server.OR_API + "/key")] = (401, None); self.assertIsNone(server.openrouter_usage())
    def test_status_route(self):
        self.assertEqual(self.api("/api/openrouter")[1], {"connected": False, "key": None})
        server.OR_ENV.write_text(f"OPENROUTER_API_KEY={KEY}\n")
        d = self.api("/api/openrouter")[1]; self.assertTrue(d["connected"]); self.assertEqual(d["key"]["limit"], 10.0)
        self.assertNotIn(KEY, json.dumps(d))

class Wrapper(unittest.TestCase):
    """bin/claude-openrouter with a fake claude on PATH that prints its environment and arguments."""
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(dir=TMP)); b = self.home / "fakebin"; b.mkdir()
        (b / "claude").write_text('#!/bin/sh\nenv\necho "ARGV: $*"\n'); (b / "claude").chmod(0o755)
        self.sec = self.home / "sec"; self.sec.mkdir(); (self.sec / "openrouter.env").write_text(f"OPENROUTER_API_KEY={KEY}\n")
    def run_(self, *a, **env):
        e = {"HOME": str(self.home), "PATH": f"{self.home}/fakebin:/usr/bin:/bin", "DECK_SECRETS": str(self.sec), "CLAUDE_CODE_OAUTH_TOKEN": "oauth", "ANTHROPIC_API_KEY": "real", **env}
        r = subprocess.run([str(ROOT / "bin/claude-openrouter"), *a], capture_output=True, text=True, env=e, timeout=10)
        return r, dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l and not l.startswith("ARGV")), next((l for l in r.stdout.splitlines() if l.startswith("ARGV")), "")
    def test_env_and_argv(self):
        self.assertTrue(os.access(ROOT / "bin/claude-openrouter", os.X_OK))
        r, env, argv = self.run_("--model=z-ai/glm-5.4", "--dangerously-skip-permissions", "--name=x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((env["ANTHROPIC_BASE_URL"], env["ANTHROPIC_AUTH_TOKEN"], env["ANTHROPIC_API_KEY"]), ("https://openrouter.ai/api", KEY, ""))
        self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", env)  # a setup-token login would win over the gateway
        self.assertEqual(argv, "ARGV: --model=z-ai/glm-5.4 --dangerously-skip-permissions --name=x"); self.assertNotIn(KEY, argv)
    def test_no_model(self):  # never a Claude model by default, billed through OpenRouter
        r, env, argv = self.run_("--name=x")
        self.assertEqual((r.returncode, argv), (1, "")); self.assertIn("Choose a model: claude-openrouter --model <openrouter id>", r.stderr)
    def test_model_slots(self):
        for a in (["--model=z-ai/glm-5.4"], ["--model", "z-ai/glm-5.4"]):
            r, env, argv = self.run_(*a, "--name=x")
            for k in ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL"):
                self.assertEqual(env.get(k), "z-ai/glm-5.4", (a, k))
            self.assertIn(" ".join(a), argv)  # passed on to claude as given
    def test_local_bin_claude_first(self):
        lb = self.home / ".local/bin"; lb.mkdir(parents=True); (lb / "claude").write_text('#!/bin/sh\necho "ARGV: local $*"\n'); (lb / "claude").chmod(0o755)
        self.assertEqual(self.run_("--model=x/y")[2], "ARGV: local --model=x/y")
    def test_missing_key(self):
        (self.sec / "openrouter.env").unlink()
        r, env, argv = self.run_()
        self.assertEqual(r.returncode, 1); self.assertIn("OpenRouter isn't connected. Connect it in Session Deck › Settings.", r.stdout + r.stderr); self.assertEqual(argv, "")
        (self.sec / "openrouter.env").write_text("")  # what Disconnect leaves
        r, env, argv = self.run_("--model=x/y"); self.assertEqual((r.returncode, argv), (1, "")); self.assertIn("isn't connected", r.stderr)
    def test_secrets_fallback(self):  # no DECK_SECRETS: ~/.secrets when it's a folder, else ~/.config/session-deck
        d = self.home / ".config/session-deck"; d.mkdir(parents=True); (d / "openrouter.env").write_text(f"OPENROUTER_API_KEY={KEY}\n")
        r = subprocess.run([str(ROOT / "bin/claude-openrouter"), "--model=x/y"], capture_output=True, text=True, timeout=10,
                           env={"HOME": str(self.home), "PATH": f"{self.home}/fakebin:/usr/bin:/bin"})
        self.assertIn(f"ANTHROPIC_AUTH_TOKEN={KEY}", r.stdout)
        (self.home / ".secrets").mkdir()
        r = subprocess.run([str(ROOT / "bin/claude-openrouter"), "--model=x/y"], capture_output=True, text=True, timeout=10, env={"HOME": str(self.home), "PATH": f"{self.home}/fakebin:/usr/bin:/bin"})
        self.assertEqual(r.returncode, 1)

if __name__ == "__main__": unittest.main()
