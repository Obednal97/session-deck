"""Web hardening (M13 and the deck's Low items): image types, nosniff and sandbox CSP, the page's script nonce, chat HTML without style,
Tailscale's headers believed only on the Tailscale route, file links needing the token on the local port, and private state files."""
import base64, json, os, re, socket, stat, sys, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import serve
import test_aiva_proxy as tp  # its settings keep these tests off the real tmux servers, Aiva and the owner's files
from test_aiva_proxy import server

ROOT, ME = Path(__file__).resolve().parent.parent, "me@example.com"

class Hardening(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.loc, cls.ts = serve(), serve(True)
    @classmethod
    def tearDownClass(cls):
        for s in (cls.loc, cls.ts): s.shutdown(); s.server_close()
    def setUp(self): server.HITS.clear()

    def req(self, path, srv=None, method="GET", body=b"", hdrs=(), host="127.0.0.1"):
        h = [f"{method} {path} HTTP/1.1", f"Host: {host}", f"Content-Length: {len(body)}", *hdrs]
        with socket.create_connection((srv or self.loc).server_address, timeout=5) as c:
            c.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + body); buf = b""
            while d := c.recv(65536): buf += d
        head, _, out = buf.partition(b"\r\n\r\n"); lines = head.decode("latin-1").split("\r\n")
        return int(lines[0].split()[1]), {k.lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}, out
    def tok(self): return ("X-Deck-Token: " + server.TOK,)

    def test_img_types(self):  # only png/jpeg/gif/webp show; svg or html a transcript claims downloads, never runs on the deck's origin
        sid, d = "0" * 8 + "-0000-0000-0000-" + "0" * 12, server.PROJ / "-x"; d.mkdir(parents=True, exist_ok=True); f = d / f"{sid}.jsonl"
        blk = lambda mt, data: {"type": "image", "source": {"type": "base64", "media_type": mt, "data": base64.b64encode(data).decode()}}
        kinds = [("image/png", b"\x89PNG"), ("IMAGE/JPEG", b"\xff\xd8"), ("image/svg+xml", b"<svg onload=alert(1)>"), ("text/html", b"<script>alert(1)</script>"),
                 ("image/png\r\nX-Evil: 1", b"x"), (None, b"\x89PNG")]
        f.write_text("".join(json.dumps({"type": "user", "message": {"content": [blk(mt, b)]}}) + "\n" for mt, b in kinds)); self.addCleanup(f.unlink)
        for n, want in enumerate(("image/png", "image/jpeg", None, None, None, "image/png")):
            code, h, out = self.req(f"/api/img/{sid}/{n}/0/-1", hdrs=self.tok())
            self.assertEqual((code, out, h["x-content-type-options"]), (200, kinds[n][1], "nosniff"), n)
            self.assertEqual(h["content-type"], want or "application/octet-stream", n); self.assertNotIn("x-evil", h)
            self.assertEqual(h.get("content-disposition"), None if want else "attachment", n)
            self.assertEqual(h["content-security-policy"], "default-src 'none'; sandbox", n)

    def test_headers_everywhere(self):  # JSON and errors get nosniff and the sandbox; the page its own CSP; scripts no CSP (sw.js would take it on)
        for p, ct, csp in (("/api/prefs", "application/json", "default-src 'none'; sandbox"), ("/nope", "application/json", "default-src 'none'; sandbox"),
                           ("/sw.js", "text/javascript; charset=utf-8", None), ("/vendor/purify.min.js", "text/javascript; charset=utf-8", None)):
            code, h, _ = self.req(p, hdrs=self.tok())
            self.assertEqual((h["content-type"], h["x-content-type-options"], h.get("content-security-policy")), (ct, "nosniff", csp), p)

    def test_page_script_nonce(self):  # no 'unsafe-inline' for script: each load's nonce is on both inline scripts and nowhere else
        seen = set()
        for _ in range(2):
            code, h, out = self.req("/")
            csp = h["content-security-policy"]; sc = re.search(r"script-src ([^;]*)", csp)[1]
            self.assertNotIn("unsafe-inline", sc); n = re.fullmatch(r"'self' 'nonce-([\w-]{24})'", sc)[1]; seen.add(n)
            tags = re.findall(rb"<script[^>]*>", out)
            self.assertEqual([t for t in tags if b"src=" not in t], [f'<script nonce="{n}">'.encode()] * 2)
            self.assertNotIn(b"<script>", out); self.assertNotIn("{n}", csp)
        self.assertEqual(len(seen), 2)
        self.assertIsNone(re.search(r"""<[^>]*\son[a-z]+\s*=|javascript:""", (ROOT / "index.html").read_text()))  # no inline handlers, which a nonce can't cover

    def test_chat_html_no_style(self):  # DOMPurify 3.5.1 from npm: no <style> or style=, no form controls, and no id/name, which would shadow the deck's own $('ta')
        self.assertIn(b"@license DOMPurify 3.5.1 ", (ROOT / "vendor/purify.min.js").read_bytes()[:120])
        self.assertIn("DOMPurify.setConfig({FORBID_TAGS:['style','form','textarea','select','button'],FORBID_ATTR:['style','id','name'],ALLOW_DATA_ATTR:false})", (ROOT / "index.html").read_text())

    def test_forged_tailscale_headers_on_local_port(self):  # another account on the Mac can't use the login, or burn its sign-in limits
        fake = (f"Tailscale-User-Login: {ME}", "Sec-Fetch-Site: same-origin", f"Origin: {server.ORIGIN}", "Content-Type: application/json")
        self.assertEqual(json.loads(self.req("/api/auth/state", hdrs=fake)[2]), {"ts": False})
        for _ in range(45): self.assertEqual(self.req("/api/auth/login/begin", method="POST", body=b"{}", hdrs=fake)[0], 404)
        self.assertEqual(self.req("/api/prefs", hdrs=fake + self.tok())[0], 401)  # a proxy's headers on the token port: refused, as before
        self.assertNotIn(ME, server.HITS)
        code, _, out = self.req("/api/auth/login/begin", self.ts, "POST", b"{}", fake, host="localhost")
        self.assertEqual((code, json.loads(out)["error"]), (404, "No passkeys yet. Set one up first."))  # not 429
        self.assertEqual(json.loads(self.req("/api/auth/state", self.ts, hdrs=fake, host="localhost")[2])["login"], ME)

    def test_wrong_keys_on_local_port_dont_lock_out_the_phone(self):
        for _ in range(10): self.assertEqual(self.req("/api/siri/" + "x" * 24, method="POST", body=b"hi")[0], 401)
        self.assertEqual(self.req("/api/siri/" + "x" * 24, method="POST", body=b"hi")[0], 429)
        self.assertEqual(self.req("/api/siri/" + "x" * 24, self.ts, "POST", b"hi", (f"Tailscale-User-Login: {ME}",), "localhost")[0], 401)
        sec = Path(tp.TMP, "loc.secret"); sec.write_text("right-" + "x" * 20); old, server.AIVA_LOC_SECRET = server.AIVA_LOC_SECRET, sec
        self.addCleanup(setattr, server, "AIVA_LOC_SECRET", old)
        auth = ("Authorization: Basic " + base64.b64encode(b"u:nope").decode(),)
        for _ in range(20): self.assertEqual(self.req("/api/aiva/location", method="POST", body=b"{}", hdrs=auth)[0], 401)
        self.assertEqual(self.req("/api/aiva/location", method="POST", body=b"{}", hdrs=auth)[0], 429)
        self.assertEqual(self.req("/api/aiva/location", self.ts, "POST", b"{}", auth + (f"Tailscale-User-Login: {ME}",), "localhost")[0], 401)

    def test_file_link_needs_token_locally(self):
        p = server.UPL / "made.pdf"; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b"%PDF-1"); self.addCleanup(p.unlink)
        url = "/" + server.out_files([str(p)])[0]["url"]
        self.assertEqual(self.req(url)[0], 404)  # any account on the Mac reaches this port
        self.assertEqual(self.req(url, hdrs=(f"Tailscale-User-Login: {ME}",))[0], 404)
        self.assertEqual(self.req(url + "&tok=wrong")[0], 404)
        code, h, out = self.req(url + "&tok=" + server.TOK); self.assertEqual((code, out, h["x-content-type-options"]), (200, b"%PDF-1", "nosniff"))
        self.assertEqual(self.req(url, self.ts, hdrs=(f"Tailscale-User-Login: {ME}",), host="localhost")[0], 200)  # the phone: its login, as before
        self.assertEqual(self.req(url, self.ts, hdrs=("Tailscale-User-Login: stranger@example.com",), host="localhost")[0], 404)
        self.assertIn("fUrl=f=>f.url+(TS?'':'&tok='+encodeURIComponent(TOK))", (ROOT / "index.html").read_text())

    def test_session_or_token_alone_no_siri_or_location(self):  # ts.net is a public suffix: another tailnet page is same-site and gets the cookie
        for sf in ((), ("Sec-Fetch-Site: same-site",)):
            self.assertEqual(self.req("/api/siri", method="POST", body=b"", hdrs=self.tok() + sf)[0], 401, sf)
            self.assertEqual(self.req("/api/aiva/location", method="POST", body=b"{}", hdrs=self.tok() + sf)[0], 401, sf)
        code, _, out = self.req("/api/siri", method="POST", body=b"", hdrs=self.tok() + ("Sec-Fetch-Site: same-origin",))
        self.assertEqual((code, out), (200, b"I didn't catch anything to send."))

    def test_gets_only_from_the_page(self):
        self.assertEqual(self.req("/api/prefs", hdrs=self.tok() + ("Sec-Fetch-Site: same-site",))[0], 403)
        self.assertEqual(self.req("/api/prefs", hdrs=self.tok() + ("Sec-Fetch-Site: cross-site",))[0], 403)
        for sf in ((), ("Sec-Fetch-Site: same-origin",), ("Sec-Fetch-Site: none",)): self.assertEqual(self.req("/api/prefs", hdrs=self.tok() + sf)[0], 200, sf)

    def test_post_body_must_be_an_object(self):
        h = self.tok() + ("Sec-Fetch-Site: same-origin", "Content-Type: application/json")
        for b in (b"[]", b"null", b"1", b'"x"'):
            for p in ("/api/rename", "/api/new", "/api/merge", "/api/end", "/api/siri/name", "/api/push/subscribe", "/api/send"):
                self.assertEqual(self.req(p, method="POST", body=b, hdrs=h)[0], 400, (p, b))

    def test_auth_body_lengths(self):  # the passkey routes read the body as the rest do: a bad length is a 400, never a read until the client gives up
        base = (f"Tailscale-User-Login: {ME}", f"Origin: {server.ORIGIN}", "Sec-Fetch-Site: same-origin", "Content-Type: application/json")
        for n, want in (("-1", 400), ("abc", 400), ("70000", 413)):
            h = [f"POST /api/auth/login/begin HTTP/1.1", "Host: localhost", f"Content-Length: {n}", *base]
            with socket.create_connection(self.ts.server_address, timeout=5) as c:
                c.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + b"{}"); self.assertEqual(int(c.recv(300).split()[1]), want, n)

    def test_file_link_signature_first(self):  # a forged link is a 404 before its path is touched (a NUL used to raise in resolve())
        pb = server.b64u(b"/tmp/x\0y.pdf"); exp = str(int(time.time()) + 60)
        self.assertEqual(self.req(f"/api/file/{exp}.{pb}.{'A' * 43}/x.pdf?tok={server.TOK}")[0], 404)

    def test_missing_secrets_are_made_and_saved(self):  # a file without the push key used to get a new one each start, never saved
        d = Path(tp.TMP, "sec"); d.mkdir(exist_ok=True); f = d / "session-deck.json"; f.write_text(json.dumps({"token": "t", "cookie_key": "c", "siri_key": "s"}))
        old = server.SECRETS, server.SECRET_FILE; server.SECRETS, server.SECRET_FILE = d, f; self.addCleanup(lambda: (setattr(server, "SECRETS", old[0]), setattr(server, "SECRET_FILE", old[1])))
        got = server.load_secrets(); saved = json.loads(f.read_text())
        self.assertEqual((got["token"], saved["token"]), ("t", "t")); self.assertTrue(saved["vapid_pem"].startswith("-----BEGIN PRIVATE KEY")); self.assertEqual(got, saved)
        self.assertEqual(server.load_secrets(), saved)

    def test_push_payload_and_vapid(self):  # the crypto runs with the module's own imports
        from cryptography.hazmat.primitives.asymmetric import ec
        ua = ec.generate_private_key(ec.SECP256R1()); pub = ua.public_key().public_bytes(server.serialization.Encoding.X962, server.serialization.PublicFormat.UncompressedPoint)
        body = server.encrypt(server.b64u(pub), server.b64u(b"0123456789abcdef"), b"hi")
        self.assertEqual(body[16:21], b"\0\0\x10\0\x41"); self.assertTrue(server.vapid_header("https://web.push.apple.com/x").startswith("vapid t="))
        self.assertEqual(json.loads(self.req("/api/push/key", hdrs=self.tok())[2])["key"], server.b64u(server.vapid()[1]))

    def test_odd_entries_dont_break_their_neighbours(self):  # a bad stored push key stopped every later device; an odd Codex cache entry broke /api/config
        self.assertEqual(server.push_one({"endpoint": "https://web.push.apple.com/x", "keys": {"p256dh": "AAAA", "auth": "AAAA"}}, {}), 0)
        h = Path(tp.TMP, "codexhome"); h.mkdir(exist_ok=True); old = server.codex_home; server.codex_home = lambda: h
        try:
            (h / "models_cache.json").write_text(json.dumps({"models": [5, {"slug": "b", "visibility": "list", "priority": 1}]}))
            self.assertEqual(server.codex_models(), [{"id": "b", "name": "b"}])
            (h / "models_cache.json").write_text(json.dumps({"models": [{"slug": "a", "visibility": "list", "priority": "x"}, {"slug": "b", "visibility": "list", "priority": 1}]}))
            self.assertEqual(server.codex_models(), [])
        finally: server.codex_home = old

    def test_hand_edited_state_files_read_as_empty(self):  # a list or a number in a state file used to raise in prefs() and the setup-code check
        h = self.tok() + ("Sec-Fetch-Site: same-origin", "Content-Type: application/json")
        old = server.PREFS.read_bytes() if server.PREFS.exists() else None
        def back(): server.PREFS.write_bytes(old) if old is not None else server.PREFS.unlink(missing_ok=True)
        self.addCleanup(back); server.PREFS.parent.mkdir(parents=True, exist_ok=True); server.PREFS.write_text("[1, 2]")
        self.assertEqual(self.req("/api/prefs", hdrs=h), self.req("/api/prefs", hdrs=h)); self.assertEqual(self.req("/api/prefs", hdrs=h)[0], 200)
        c = server.CODES; c.parent.mkdir(parents=True, exist_ok=True); c.write_text("[]"); self.addCleanup(c.unlink, missing_ok=True)
        self.assertFalse(server.setup_code_ok("ABCDE-FGHJK")); self.assertEqual(server.jget(c, list), []); self.assertEqual(server.jget(Path(tp.TMP, "none.json")), {})

    def test_reasons_the_page_shows(self):  # 409 is the status the page shows the reason for: the Siri name's used to vanish as a 400
        h = self.tok() + ("Sec-Fetch-Site: same-origin", "Content-Type: application/json")
        code, _, out = self.req("/api/siri/name", method="POST", body=b'{"name": "<b>"}', hdrs=h)
        self.assertEqual((code, json.loads(out)), (409, {"error": "Use up to 30 letters, numbers or spaces."}))

    def test_bad_numbers_in_the_address(self):  # ?n=x was an uncaught ValueError
        class R: path = "/api/x?n=x&n=5&cols=120&q=%20a"
        self.assertEqual((server.narg(R, "n", 60), server.narg(R, "cols", 80), server.narg(R, "rows", 24), server.arg(R, "q"), server.arg(R, "z", None)), (60, 120, 24, " a", None))

    def test_loops_log_and_go_on(self):  # roomy's and tidy_uploads' errors were swallowed, and one failing stopped the others
        import contextlib, io
        n, stop = [], []
        def boom():
            if stop: raise SystemExit  # ends the loop's thread (it catches Exception only)
            raise OSError("disk")
        def ok(): n.append(1)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            server.loop(0.02, boom, ok, first=True); end = time.time() + 5
            while len(n) < 3 and time.time() < end: time.sleep(0.01)
            stop.append(1); time.sleep(0.1)
        self.assertGreater(len(n), 2); self.assertIn("boom: OSError: disk", buf.getvalue())

    def test_subprocess_failures_are_none(self):
        self.assertIsNone(server.cp(["sleep", "5"], timeout=0.2)); self.assertIsNone(server.cp(["/nonexistent/x"]))
        self.assertEqual(server.cp(["sh", "-c", "read x; echo $x-"], "hi\n").stdout, "hi-\n")
        d = {}
        for i in range(60): server.keep(d, i, i)
        self.assertEqual(list(d), list(range(10, 60)))

    def test_state_files_private(self):
        server.save_subs([]); server.save(); server.put(Path(tp.TMP, "runs.json"), "{}")
        for f in (server.PUSH_FILE, server.STORE, Path(tp.TMP, "runs.json")): self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), 0o600, f)

if __name__ == "__main__": unittest.main()
