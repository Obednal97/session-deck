"""Passkey sign-in on the Tailscale route, the only way in from another device: a software P-256 key plays the phone's passkey
through register and login, against server.H with ts=True. Origin, challenge, counter, cookie and setup-code checks."""
import hashlib, http.client, json, sys, tempfile, time, unittest
from pathlib import Path
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import boot, pinned, serve
TMP = tempfile.mkdtemp()
server = boot(TMP, "deckpasstest")
ME, ORIGIN = "me@example.com", "https://localhost"
setUpModule, tearDownModule = pinned(server, dict(DB={}, CHAL={}, HITS={}, STORE=Path(TMP, "passkeys.json"), CODES=Path(TMP, "setup-codes.json"), RP_ID="localhost",
                                                  ORIGIN=ORIGIN, TS_USERS={ME, "other@example.com"}, HOSTS=server.HOSTS | {"localhost"}))

def cb(v):  # just enough CBOR for an attestation object
    def head(t, n): return bytes([t << 5 | n]) if n < 24 else bytes([t << 5 | 24, n]) if n < 256 else bytes([t << 5 | 25]) + n.to_bytes(2, "big")
    if isinstance(v, int): return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes): return head(2, len(v)) + v
    if isinstance(v, str): return head(3, len(v.encode())) + v.encode()
    return head(5, len(v)) + b"".join(cb(k) + cb(x) for k, x in v.items())

class Key:  # a passkey: P-256, counter chosen per use
    def __init__(self, cid=b"cred-1"):
        self.k, self.cid = ec.generate_private_key(ec.SECP256R1()), cid
    def ad(self, n, flags=5, extra=b""): return hashlib.sha256(b"localhost").digest() + bytes([flags]) + n.to_bytes(4, "big") + extra
    def cdj(self, kind, ch, origin=ORIGIN): return json.dumps({"type": kind, "challenge": ch, "origin": origin}).encode()
    def create(self, ch, n=0, **kw):
        p = self.k.public_key().public_numbers()
        cose = {1: 2, 3: -7, -1: 1, -2: p.x.to_bytes(32, "big"), -3: p.y.to_bytes(32, "big")}
        att = cb({"fmt": "none", "attStmt": {}, "authData": self.ad(n, 0x45, bytes(16) + len(self.cid).to_bytes(2, "big") + self.cid + cb(cose))})
        return {"clientDataJSON": server.b64u(self.cdj("webauthn.create", ch, **kw)), "attestationObject": server.b64u(att), "name": "Test phone"}
    def get(self, ch, n=0, **kw):
        cdj, ad = self.cdj("webauthn.get", ch, **kw), self.ad(n)
        return {"id": server.b64u(self.cid), "clientDataJSON": server.b64u(cdj), "authenticatorData": server.b64u(ad),
                "signature": server.b64u(self.k.sign(ad + hashlib.sha256(cdj).digest(), ec.ECDSA(hashes.SHA256())))}

class Passkeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.srv = serve(True); cls.addClassCleanup(lambda: (cls.srv.shutdown(), cls.srv.server_close()))
    def setUp(self):
        for d in (server.DB, server.CHAL, server.HITS): d.clear()
        server.CODES.unlink(missing_ok=True); self.ck, self.key = "", Key()

    def req(self, path, body=None, login=ME, origin=ORIGIN, ck=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        h = {"Host": "localhost", "Tailscale-User-Login": login, "Origin": origin, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"}
        if (ck := self.ck if ck is None else ck): h["Cookie"] = f"{server.CK}={ck}"
        c.request("GET" if body is None else "POST", path, json.dumps(body) if body is not None else None, h); r = c.getresponse()
        sc = r.getheader("Set-Cookie") or ""
        if sc.startswith(server.CK + "="): self.ck = sc.split(";")[0].split("=", 1)[1]
        out = (r.status, json.loads(r.read() or b"{}")); c.close(); return out

    def register(self, token=None, n=0, **kw):
        st, b = self.req("/api/auth/register/begin", {"token": server.TOK if token is None else token})
        if st != 200: return st, b
        return self.req("/api/auth/register/finish", self.key.create(b["challenge"], n, **kw))

    def login(self, n=0, **kw):
        st, b = self.req("/api/auth/login/begin", {}); self.assertEqual(st, 200, b)
        return self.req("/api/auth/login/finish", self.key.get(b["challenge"], n, **kw))

    def signed_in(self, **kw): return self.req("/api/auth/state", **kw)[1].get("signedIn")

    def test_register_then_sign_in(self):
        self.assertEqual(self.register(), (200, {"ok": True})); self.assertTrue(self.signed_in())
        self.ck = ""; self.assertFalse(self.signed_in())
        self.assertEqual(self.login(), (200, {"ok": True})); self.assertTrue(self.signed_in())
        self.assertEqual(self.req("/api/auth/passkeys")[1]["passkeys"][0]["name"], "Test phone")
        self.assertEqual(self.req("/api/auth/logout", {})[0], 200); self.assertFalse(self.signed_in())

    def test_first_passkey_needs_the_token(self):
        self.assertEqual(self.register(token="wrong")[0], 403); self.assertEqual(server.DB[ME]["creds"], [])

    def test_wrong_origin_refused(self):
        self.assertEqual(self.req("/api/auth/register/begin", {"token": server.TOK}, origin="https://evil.example")[0], 403)
        self.assertEqual(self.register(origin="https://evil.example")[0], 400)  # the origin inside the signed clientDataJSON
        self.assertEqual(server.DB[ME]["creds"], []); self.register(); self.ck = ""
        self.assertEqual(self.login(origin="https://evil.example")[0], 400); self.assertFalse(self.signed_in())

    def test_a_challenge_works_once(self):
        self.register(); self.ck = ""
        st, b = self.req("/api/auth/login/begin", {}); a = self.key.get(b["challenge"])
        self.assertEqual(self.req("/api/auth/login/finish", a)[0], 200); self.ck = ""
        self.assertEqual(self.req("/api/auth/login/finish", a)[0], 400); self.assertFalse(self.signed_in())
        self.assertEqual(self.req("/api/auth/login/finish", self.key.get(server.b64u(b"made up" * 4)))[0], 400)

    def test_counter_must_go_up(self):  # a cloned key replays an old count; Apple's passkeys always send 0, which is allowed
        self.register(n=5); self.ck = ""
        self.assertEqual(self.login(n=6)[0], 200); self.ck = ""
        self.assertEqual(self.login(n=6)[0], 400); self.assertEqual(self.login(n=2)[0], 400); self.assertEqual(self.login(n=0)[0], 400)
        self.key, self.ck = Key(b"cred-2"), ""; server.DB.clear(); self.register(n=0); self.ck = ""
        self.assertEqual(self.login(n=0)[0], 200)

    def test_another_key_cannot_sign(self):
        self.register(); self.ck = ""; self.key = Key()  # same credential id, different private key
        self.assertEqual(self.login()[0], 400); self.assertFalse(self.signed_in())

    def test_cookie_is_signed_bound_and_expires(self):
        self.register(); ck = self.ck
        self.assertFalse(self.signed_in(login="other@example.com"))  # another allowed login can't use it
        lb, sid, mac = ck.split("."); self.assertFalse(self.signed_in(ck=f"{lb}.{sid}.{mac[:-2]}AA"))
        self.assertFalse(self.signed_in(ck=f"{server.b64u(b'other@example.com')}.{sid}.{mac}"))
        server.DB[ME]["sessions"][sid]["exp"] = time.time() - 1; self.assertFalse(self.signed_in(ck=ck))

    def test_deleting_a_passkey_ends_its_sessions(self):
        self.register(); cid = server.DB[ME]["creds"][0]["id"]
        self.assertEqual(self.req("/api/auth/passkeys/delete", {"id": cid})[0], 200)
        self.assertFalse(self.signed_in()); self.assertEqual(server.DB[ME]["creds"], [])

    def test_setup_code_works_once(self):
        code = "ABCDEFGHJK"; server.put(server.CODES, json.dumps({hashlib.sha256(code.encode()).hexdigest(): time.time() + 60}))
        self.assertEqual(self.register(token="abcde-fghjk"), (200, {"ok": True}))  # typed as shown, in any case
        self.assertFalse(server.CODES.exists()); self.ck = ""; self.key = Key(b"cred-2")
        self.assertEqual(self.register(token=code)[0], 403); self.assertEqual(len(server.DB[ME]["creds"]), 1)

    def test_expired_setup_code(self):
        server.put(server.CODES, json.dumps({hashlib.sha256(b"ABCDEFGHJK").hexdigest(): time.time() - 1}))
        self.assertEqual(self.register(token="ABCDEFGHJK")[0], 403)

    def test_login_not_on_the_list(self):
        self.assertEqual(self.req("/api/auth/state", login="stranger@example.com")[0], 403)

if __name__ == "__main__": unittest.main()
