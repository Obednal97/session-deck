"""Remote chats: a server's transcript mirrored under RMIR, with fake_ssh_run.sh as ssh: the "server" is this Mac with HOME at a temp folder."""
import http.client, json, os, shlex, subprocess, sys, tempfile, threading, time, unittest, urllib.parse, uuid
from unittest import mock
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json", DECK_TMUX_SOCKET="decktest", DECK_SHOW_TEST="1", DECK_SSH_CM=f"{TMP}/cm",
                  DECK_SSH_BIN=str(Path(__file__).resolve().parent / "fake_ssh_run.sh"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
# another test module may have imported server first, with its own settings: never let these tests reach the real tmux servers, ssh or ~/.claude
PINS = dict(TMUX_SOCKS=["decktest"], SSH_BIN=os.environ["DECK_SSH_BIN"], SSH_CM=Path(os.environ["DECK_SSH_CM"]), SSH_HOSTS=Path(os.environ["DECK_SSH_HOSTS"]),
            RMIR=Path(TMP) / "remote", PROJ=Path(TMP) / "projects", UPL=Path(TMP) / "uploads")
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, PINS)

def guard():  # a real check, not assert (python -O drops those): never run against the real tmux servers or ssh
    if server.TMUX_SOCKS != ["decktest"] or not server.SSH_BIN.endswith(("/fake_ssh.sh", "/fake_ssh_run.sh")): raise RuntimeError("tests would reach the real tmux or ssh")

def line(role, text, cwd="/root"):
    return json.dumps({"type": role, "cwd": cwd, "timestamp": "2026-11-18T10:00:00Z", "message": {"role": role, "content": [{"type": "text", "text": text}]}}) + "\n"


class Mirror(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = {k: getattr(server, k) for k in PINS}, os.environ.get("CLAUDE_CONFIG_DIR")
        for k, v in PINS.items(): setattr(server, k, v)
        guard()
        os.environ.pop("CLAUDE_CONFIG_DIR", None)  # the fake server's Claude folder must be its own $HOME/.claude
    @classmethod
    def tearDownClass(cls):
        for k, v in cls.old[0].items(): setattr(server, k, v)
        if cls.old[1] is not None: os.environ["CLAUDE_CONFIG_DIR"] = cls.old[1]

    def setUp(self):
        self.home = Path(tempfile.mkdtemp()); os.environ["FAKE_SSH_HOME"] = str(self.home)
        server.ssh_hosts_write([]); server._SYNC.clear()
        self.h, _ = server.ssh_host_save({"addr": "pi@10.0.0.5", "auth": "key", "name": "Pi"}); self.hid = self.h["id"]
        self.sid = str(uuid.uuid4())
        self.sf = self.home / ".claude/projects/-root" / f"{self.sid}.jsonl"
        (self.sf.parent / self.sid / "subagents").mkdir(parents=True)
        self.sf.write_text(line("user", "hi") + line("assistant", "hello"))
        self.sub = self.sf.parent / self.sid / "subagents"
        (self.sub / "agent-a1.jsonl").write_text(line("user", "sub task"))
        (self.sub / "agent-a1.meta.json").write_text(json.dumps({"toolUseId": "t1", "description": "look"}))
        self.mir = server.RMIR / self.hid / f"{self.sid}.jsonl"

    def sync(self):
        server._SYNC.clear(); return server.ssh_sync(self.h, self.sid)

    def spy(self):  # the stdout sizes of ssh_run calls
        sizes, real = [], server.ssh_run
        def run(*a, **k):
            r = real(*a, **k); sizes.append(len(r.stdout)); return r
        server.ssh_run = run; self.addCleanup(setattr, server, "ssh_run", real)
        return sizes

    def test_first_sync(self):
        self.assertEqual(server.ssh_sync(self.h, self.sid), self.mir)
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        for n in ("agent-a1.jsonl", "agent-a1.meta.json"):
            self.assertEqual((self.mir.parent / self.sid / "subagents" / n).read_bytes(), (self.sub / n).read_bytes(), n)
        self.assertEqual(server.remote_of(self.mir), self.hid)
        self.assertIsNone(server.remote_of(self.sf))
        self.assertEqual(os.stat(server.RMIR).st_mode & 0o777, 0o700)

    def test_throttle_and_down(self):
        self.assertEqual(self.sync(), self.mir)
        with open(self.sf, "a") as fh: fh.write(line("user", "more"))
        self.assertEqual(server.ssh_sync(self.h, self.sid), self.mir)  # within 1.5 s: no run, the mirror as it was
        self.assertNotEqual(self.mir.read_bytes(), self.sf.read_bytes())
        down = Path(TMP) / "down"; down.touch(); os.environ["FAKE_SSH_DOWN"] = str(down); self.addCleanup(down.unlink)
        before = self.mir.read_bytes()
        self.assertEqual(self.sync(), self.mir)  # exit 255: the mirror stays
        self.assertEqual(self.mir.read_bytes(), before)
        def slow(*a, **k): raise subprocess.TimeoutExpired("ssh", 30)
        real = server.ssh_run; server.ssh_run = slow; self.addCleanup(setattr, server, "ssh_run", real)
        self.assertEqual(self.sync(), self.mir)  # a slow server: the same
        self.assertEqual(self.mir.read_bytes(), before)

    def test_append_only_new_bytes(self):
        self.sync(); sizes = self.spy()
        new = line("assistant", "x" * 5000)
        with open(self.sf, "a") as fh: fh.write(new)
        ino = self.mir.stat().st_ino
        self.assertEqual(self.sync(), self.mir)
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        self.assertEqual(self.mir.stat().st_ino, ino)
        self.assertLess(sizes[-1], len(new) + 200)
        self.sync(); self.assertLess(sizes[-1], 200)  # nothing new: a header only

    def test_shrunk_file_rewritten(self):
        self.sync()
        self.assertEqual([i["text"] for i in server.messages(self.mir)], ["hi", "hello"])
        self.sf.write_text(line("user", "new"))  # shorter than the mirror (a /clear, a compaction rewrite)
        self.assertEqual(self.sync(), self.mir)
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        self.assertEqual([i["text"] for i in server.messages(self.mir)], ["new"])
        (self.sub / "agent-a1.meta.json").write_text(json.dumps({"toolUseId": "t1", "description": "looked it up"}))  # rewritten, not appended to: it comes whole
        self.sync()
        self.assertEqual((self.mir.parent / self.sid / "subagents/agent-a1.meta.json").read_bytes(), (self.sub / "agent-a1.meta.json").read_bytes())

    def test_half_line(self):
        last = line("assistant", "the end")
        with open(self.sf, "a") as fh: fh.write(last[:20])
        self.sync()
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        self.assertEqual([i["text"] for i in server.messages(self.mir)], ["hi", "hello"])
        with open(self.sf, "a") as fh: fh.write(last[20:])
        self.sync()
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        self.assertEqual([i["text"] for i in server.messages(self.mir)], ["hi", "hello", "the end"])

    def test_big_first_sync_comes_in_parts(self):  # a first sync that couldn't finish in 30 s started again from byte 0 on every poll
        old = server.SYNC_MAX; server.SYNC_MAX = 100; self.addCleanup(setattr, server, "SYNC_MAX", old)
        self.sf.write_text("".join(line("user", f"message {n}") for n in range(20)))
        self.sync(); self.assertEqual(self.mir.stat().st_size, 100)  # a part, cut mid-line: messages() waits for the rest of a line
        for _ in range(200):
            self.sync()
            if self.mir.exists() and self.mir.stat().st_size == self.sf.stat().st_size: break
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        self.assertEqual(len(server.messages(self.mir)), 20)

    def test_timed_out_sync_keeps_whole_frames(self):
        self.sync(); n = self.mir.stat().st_size
        with open(self.sf, "a") as fh: fh.write(line("user", "more"))
        real = server.ssh_run
        def slow(*a, **k):
            r = real(*a, **k); raise subprocess.TimeoutExpired("ssh", 30, output=r.stdout + b"%s/subagents/agent-x.jsonl 0 99\npart" % self.sid.encode())  # the last frame cut off
        server.ssh_run = slow; self.addCleanup(setattr, server, "ssh_run", real)
        self.assertEqual(self.sync(), self.mir); self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes()); self.assertGreater(self.mir.stat().st_size, n)

    def test_edited_host_is_asked_again(self):
        server._RINFO[self.hid] = (time.time(), {"engines": ["claude"], "tmux": True}); server._RSCAN[self.hid] = [0, [{"pid": 1}], time.time()]
        server.ssh_host_save({"id": self.hid, "addr": "pi@10.0.0.6", "auth": "key", "name": "Pi"})
        self.assertNotIn(self.hid, server._RINFO); self.assertNotIn(self.hid, server._RSCAN)

    def test_mirror_out_of_step(self):  # a mirror that isn't the size the server appends from is dropped, then fetched whole
        self.sync()
        with open(self.mir, "ab") as fh: fh.write(b"junk")
        with open(self.sf, "a") as fh: fh.write(line("user", "more"))
        real, n = server.ssh_run, self.mir.stat().st_size
        def stale(h, script, inp, *a, **k): return real(h, script, inp.replace(b" %d\n" % n, b" %d\n" % (n - 4)), *a, **k)  # the server appends from n - 4
        server.ssh_run = stale; self.addCleanup(setattr, server, "ssh_run", real)
        self.sync(); server.ssh_run = real
        self.assertFalse(self.mir.exists())
        self.sync(); self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())

    def test_bad_names(self):
        real, calls = server.ssh_run, []
        def fake(h, script, *a, **k):
            calls.append(script)
            return subprocess.CompletedProcess([], 0, b"../x.jsonl 0 3\nabc\n/etc/x 0 3\nabc\n%s/../../y.jsonl 0 3\nabc\n%s.jsonl 0 2\nok\n" % (self.sid.encode(), self.sid.encode()), b"")
        server.ssh_run = fake; self.addCleanup(setattr, server, "ssh_run", real)
        before = set(Path(TMP).rglob("*"))
        self.assertEqual(self.sync(), self.mir)
        self.assertEqual(self.mir.read_bytes(), b"ok")
        made = {p for p in set(Path(TMP).rglob("*")) - before if p.is_file()}
        self.assertEqual(made, {self.mir})
        calls.clear()
        self.assertIsNone(server.ssh_sync(self.h, "../../x"))
        self.assertIsNone(server.ssh_sync(self.h, self.sid.upper()))
        self.assertIsNone(server.chat_file("not-a-uuid", self.hid))
        self.assertIsNone(server.chat_file("not-a-uuid"))
        self.assertEqual(calls, [])

    def test_unmirrored_names_not_sent(self):  # a file Python won't mirror must not be sent at all, or it comes whole on every sync
        for n in ("agent-acompact-1a2b.jsonl", "agent-a1.jsonl.bak", "agent-.jsonl", "agent-x.y.jsonl"): (self.sub / n).write_text(line("user", "y" * 4000))
        self.sync(); sizes = self.spy(); self.sync()
        self.assertLess(sizes[-1], 200)
        self.assertEqual(sorted(p.name for p in (self.mir.parent / self.sid / "subagents").iterdir()), ["agent-a1.jsonl", "agent-a1.meta.json"])

    def test_cut_short(self):  # a file that shrank while it was read sends fewer bytes than its header says: nothing of it is written
        self.sync(); before = self.mir.read_bytes()
        real = server.ssh_run
        server.ssh_run = lambda *a, **k: subprocess.CompletedProcess([], 0, b"%s.jsonl 0 30\nshort\n\n%s/subagents/agent-a1.jsonl 0 2\nhi\n" % (self.sid.encode(), self.sid.encode()), b"")
        self.addCleanup(setattr, server, "ssh_run", real)
        self.assertEqual(self.sync(), self.mir)
        self.assertEqual(self.mir.read_bytes(), before)

    def test_no_transcript(self):
        self.assertIsNone(server.ssh_sync(self.h, str(uuid.uuid4())))

    def test_chat_file(self):
        self.assertIsNone(server.find_file(self.sid))
        self.assertIsNone(server.chat_file(self.sid))  # no host and no mirror: nothing to sync from
        self.assertEqual(server.chat_file(self.sid, self.hid), self.mir)
        self.assertEqual(server.find_file(self.sid), self.mir)
        with open(self.sf, "a") as fh: fh.write(line("user", "more"))
        server._SYNC.clear()
        self.assertEqual(server.chat_file(self.sid), self.mir)  # a mirror is enough to know the host
        self.assertEqual(self.mir.read_bytes(), self.sf.read_bytes())
        local = server.PROJ / "-Users-me" / f"{self.sid}.jsonl"; local.parent.mkdir(parents=True, exist_ok=True); local.write_text(line("user", "mac"))
        self.addCleanup(local.unlink)
        self.assertEqual(server.chat_file(self.sid, self.hid), local)  # a local transcript wins

    def test_rhistory(self):
        s2, s3 = str(uuid.uuid4()), str(uuid.uuid4()); p = self.home / ".claude/projects"
        f2 = p / "-srv-app" / f"{s2}.jsonl"; f2.parent.mkdir(parents=True)
        f2.write_text(line("user", "go", "/srv/app") + json.dumps({"type": "custom-title", "customTitle": 'Old "one"'}) + "\n" + json.dumps({"type": "ai-title", "aiTitle": "AI"}) + "\n"
                      + json.dumps({"type": "custom-title", "customTitle": 'My "x" chat'}) + "\n" + json.dumps({"type": "assistant", "timestamp": "2026-11-18T11:30:00.500Z"}) + "\n")
        f3 = p / "-srv-b" / f"{s3}.jsonl"; f3.parent.mkdir(parents=True); f3.write_text(line("user", "b", "/srv/b") + json.dumps({"type": "ai-title", "aiTitle": "Made by AI"}) + "\n")
        (p / "-srv-b" / "notes.jsonl").write_text("{}\n")  # not a session id
        now = time.time()
        for i, f in enumerate((self.sf, f3, f2, p / "-srv-b/notes.jsonl")): os.utime(f, (now - 100 + i * 10,) * 2)
        got = server.rhistory(self.h)
        self.assertEqual([x["session"] for x in got], [s2, s3, self.sid])  # newest first
        self.assertEqual(got[0], {"session": s2, "cwd": "/srv/app", "title": 'My "x" chat', "mtime": 1795001400.5})
        self.assertEqual((got[1]["cwd"], got[1]["title"]), ("/srv/b", "Made by AI"))
        self.assertEqual((got[2]["cwd"], got[2]["title"], got[2]["mtime"]), ("/root", None, 1794996000.0))
        self.assertEqual([x["session"] for x in server.rhistory(self.h, 2)], [s2, s3])
        down = Path(TMP) / "down"; down.touch(); os.environ["FAKE_SSH_DOWN"] = str(down); self.addCleanup(down.unlink)
        with self.assertRaisesRegex(RuntimeError, "Open a terminal"): server.rhistory(self.h)

    def test_remote_out_chips(self):
        self.mir.parent.mkdir(parents=True, exist_ok=True)
        self.mir.write_text(line("assistant", "Saved it as report.pdf for you.") + line("assistant", "And a copy in ~/x.pdf too."))
        items = server.messages(self.mir)
        self.assertEqual(items[0]["files"], [{"name": "report.pdf", "rpath": "/root/report.pdf", "host": self.hid}])
        self.assertEqual(items[-1]["files"], [{"name": "x.pdf", "rpath": "~/x.pdf", "host": self.hid}])
        self.assertEqual(server.out_paths("see ~/x.pdf", "/root"), [str(Path.home() / "x.pdf")])  # a local chat's ~ is still the Mac's

    def test_delete_and_tidy(self):
        self.sync()
        old = self.mir.parent / f"{uuid.uuid4()}.jsonl"; old.write_text("x\n"); os.utime(old, (1, 1))
        server.tidy_uploads()
        self.assertFalse(old.exists()); self.assertTrue(self.mir.exists())
        server.ssh_host_delete("../" + server.RMIR.name)  # a tampered id never reaches outside RMIR
        self.assertTrue(server.RMIR.exists())
        server.ssh_host_delete(self.hid)
        self.assertFalse((server.RMIR / self.hid).exists())

def until(fn, secs=5):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v: return v
        time.sleep(0.1)
    return fn()

TMUX_SHIM = """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a"; done >> "$HOME/tmux.log"; echo >> "$HOME/tmux.log"
[ "$1" = -u ] && shift
[ "$1" = new-session ] && exec cat
[ "$1" = has-session ] && { [ -e "$HOME/tmux.has" ]; exit; }
exit 0
"""  # records each call's arguments (one per line, a blank line after), then stands in for an attached client; a session "is there" while ~/tmux.has exists

def T(*a): return subprocess.run(["tmux", "-L", "decktest", *a], capture_output=True, text=True).stdout.strip()


class Chats(unittest.TestCase):
    """Remote chats: SSH terminals (sessions on decktest marked as Stage 1 and Task 3 mark them) matched to Claude's sessions json on the fake server."""
    @classmethod
    def setUpClass(cls):
        cls.old = {k: getattr(server, k) for k in (*PINS, "sockets", "input_box")}, os.environ.get("CLAUDE_CONFIG_DIR")
        for k, v in PINS.items(): setattr(server, k, v)
        guard()
        server.sockets = lambda: ["decktest"]  # tmux options are written here: never on the real servers' sessions
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        T("kill-server")
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H); cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        T("kill-server")
        for k, v in cls.old[0].items(): setattr(server, k, v)
        if cls.old[1] is not None: os.environ["CLAUDE_CONFIG_DIR"] = cls.old[1]

    def setUp(self):
        self.home = Path(tempfile.mkdtemp()); os.environ["FAKE_SSH_HOME"] = str(self.home)
        (self.home / ".claude/sessions").mkdir(parents=True)
        server.ssh_hosts_write([]); server._SYNC.clear(); server._RSCAN.clear(); server._RBOX.clear(); server._live[0] = server._rch[0] = 0
        self.h, _ = server.ssh_host_save({"addr": "pi@10.0.0.5", "auth": "key", "name": "Pi"}); self.hid = self.h["id"]
        server.input_box = lambda key, wait=0, **k: None
        self.n = 0
        b = self.home / "bin"; b.mkdir(); (b / "tmux").write_text(TMUX_SHIM); (b / "tmux").chmod(0o755)  # the server's tmux: never the Mac's real servers

    def tearDown(self):
        T("kill-server")
        server.input_box = self.old[0]["input_box"]

    def term(self, cmd="cat", hid=None, **opts):  # an SSH connection session on the Mac, as ssh_open makes it, with the remote chat's options
        hid = hid or self.hid; self.n += 1; s = f"ssh-{hid}-{self.n}"
        while s in T("list-sessions", "-F", "#{session_name}").split(): self.n += 1; s = f"ssh-{hid}-{self.n}"  # not one rstart made
        T("new-session", "-d", "-s", s, "-x", "120", "-y", "40", "-n", "Pi", cmd, ";", "set-option", "-t", f"={s}:", "@deck_ssh", hid,
          ";", "set-option", "-w", "-t", f"={s}:", "remain-on-exit", "on", *[x for k, v in opts.items() for x in (";", "set-option", "-t", f"={s}:", f"@deck_{k}", v)])
        return s, "decktest." + T("display", "-p", "-t", f"={s}:", "#{pane_id}")[1:]

    def opt(self, s, k): return T("show-options", "-v", "-t", f"={s}:", f"@deck_{k}")

    def created(self, s): return int(T("display", "-p", "-t", f"={s}:", "#{session_created}"))

    def claude(self, sid, cwd="/root/x", started=None, status="idle"):  # a live Claude on the server: a real pid, and its sessions json
        p = subprocess.Popen(["sleep", "600"]); self.addCleanup(lambda: (p.kill(), p.wait()))
        self.write(p.pid, sid, cwd, started if started is not None else time.time(), status)
        return p

    def write(self, pid, sid, cwd, started, status):
        (self.home / f".claude/sessions/{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid, "cwd": cwd, "startedAt": int(started * 1000), "status": status, "kind": "interactive"}))

    def scan(self):  # a fresh scan, waited for (matching runs on every good scan); then the list as /api/sessions sees it
        server._RSCAN.clear(); server.rscan(self.h); return server.remote_chats()

    def rc(self):  # remote_chats() asked again now, not its last second's answer
        server._rch[0] = 0; return server.remote_chats()

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=15)
        c.request("GET", path, headers={"X-Deck-Token": server.TOK}); r = c.getresponse(); return r.status, json.loads(r.read())

    def post(self, path, body):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=15)
        c.request("POST", path, json.dumps(body), {"X-Deck-Token": server.TOK, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
        r = c.getresponse(); return r.status, json.loads(r.read())

    def test_sign_in_card(self):  # Claude's sign-in screen in a remote chat: the link joined, the code typed in, sending held
        f = self.home / "screen.txt"; f.write_text(CODE_CHAT); sid = str(uuid.uuid4())
        s, pane = self.term(f"cat {f}; read c; echo GOT:$c; seq 10; while :; do sleep 60; done", claude=sid, rcwd="/root/x", rkind="plain"); self.claude(sid)
        self.assertTrue(until(lambda: "Esc to cancel" in T("capture-pane", "-p", "-t", f"={s}:")))
        st, b = self.get("/api/status/" + pane)
        self.assertEqual((st, b["login"], b["menu"], b["working"]), (200, {"step": "code", "url": URL, "text": ""}, None, False))
        self.assertEqual(self.post("/api/send", {"pane": pane, "text": "hi"})[0], 409)
        for bad in ("a b", "", "x" * 501, 7): self.assertEqual(self.post("/api/login", {"pane": pane, "code": bad})[0], 400, bad)
        self.assertEqual(self.post("/api/login", {"pane": pane, "code": " abc#def \n"}), (200, {"ok": True}))
        self.assertTrue(until(lambda: "GOT:abc#def" in T("capture-pane", "-p", "-t", f"={s}:")))
        self.assertIsNone(self.get("/api/status/" + pane)[1]["login"])  # the screen has moved on: no card, and nothing more is typed
        self.assertEqual(self.post("/api/login", {"pane": pane, "code": "abc"})[0], 409)

    def test_roomy_remote_chat(self):  # an unwatched remote chat gets room, so Claude on the server redraws its screens whole
        sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="plain"); T("resize-window", "-t", f"={s}:", "-x", "45", "-y", "30")
        o, _ = self.term(); T("resize-window", "-t", f"={o}:", "-x", "45", "-y", "30")  # a plain SSH terminal, not a chat: left alone
        server.roomy()
        self.assertEqual(T("display", "-p", "-t", f"={s}:", "#{window_width} #{window_height}"), "%d %d" % server.ROOMY)
        self.assertEqual(T("display", "-p", "-t", f"={o}:", "#{window_width} #{window_height}"), "45 30")

    def test_deck_chat_listed(self):
        sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="plain")
        self.claude(sid, status="busy")
        c = next(x for x in self.scan() if x["pane"] == pane)
        self.assertEqual((c["session"], c["state"], c["remote"], c["host"], c["rkind"], c["dropped"], c["cwd"]), (sid, "busy", True, self.hid, "plain", False, "/root/x"))
        for k in ("pane", "where", "name", "cwd", "engine", "plan", "pinned", "state", "session", "title", "mtime", "menu", "working"): self.assertIn(k, c)
        server._live[0] = 0
        self.assertNotIn(pane, {x["pane"] for x in server.live_sessions()})
        self.assertIn(pane, {x["pane"] for x in server.chats()})
        self.assertTrue(server.valid_pane(pane))
        _, d = self.get("/api/sessions")
        self.assertEqual([x["pane"] for x in d["ssh"]["chats"]], [pane]); self.assertIn("attn", d["ssh"]["chats"][0])
        self.assertNotIn(pane, {t["pane"] for t in d["ssh"]["terms"]})
        self.assertNotIn(pane, {x["pane"] for x in d["live"]})

    def test_clear_follows_pid(self):
        sid, new = str(uuid.uuid4()), str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="tmux")
        p = self.claude(sid); self.scan()
        self.assertEqual(self.opt(s, "rpid"), str(p.pid))
        self.write(p.pid, new, "/root/x", time.time(), "idle")  # /clear: the same Claude, a new session id
        self.assertEqual(next(x for x in self.scan() if x["pane"] == pane)["session"], new)
        self.assertEqual(self.opt(s, "claude"), new)

    def test_two_chats_same_folder(self):
        for order in (0, 1):
            T("kill-server")
            for j in (self.home / ".claude/sessions").iterdir(): j.unlink()
            (a, pa), (b, pb) = self.term(rcwd="/root/x", rkind="plain"), self.term(rcwd="/root/x", rkind="plain")
            real = server.ssh_terms  # b opened 3 s after a
            server.ssh_terms = lambda: [{**t, "created": t["created"] + 3 * (t["session"] == b)} for t in real()]
            self.addCleanup(setattr, server, "ssh_terms", real)
            ca = self.created(a); sa, sb = str(uuid.uuid4()), str(uuid.uuid4())
            for sid, at in ([(sa, ca + 1), (sb, ca + 4)], [(sb, ca + 4), (sa, ca + 1)])[order]: self.claude(sid, started=at)
            got = {x["pane"]: x["session"] for x in self.scan()}
            self.assertEqual(got, {pa: sa, pb: sb}, order)
            self.assertEqual((self.opt(a, "claude"), self.opt(b, "claude")), (sa, sb))
            server.ssh_terms = real

    def test_hand_typed(self):
        s, pane = self.term(); c = self.created(s)
        self.claude(str(uuid.uuid4()), started=c - 60)  # started before the terminal opened: never this terminal's
        self.assertEqual(self.scan(), [])  # no input box on screen
        server.input_box = lambda key, wait=0, **k: "" if key == pane else None
        self.assertEqual(self.scan(), [])  # Claude's box shows, but the only Claude started before the terminal
        sid = str(uuid.uuid4()); p = self.claude(sid, started=c + 2)
        ch = self.scan()
        self.assertEqual([(x["pane"], x["session"], x["rkind"]) for x in ch], [(pane, sid, "hand")])
        self.assertEqual((self.opt(s, "rkind"), self.opt(s, "rpid")), ("hand", str(p.pid)))
        p.kill(); p.wait(); server.input_box = lambda key, wait=0, **k: None
        self.assertEqual(self.scan(), [])
        self.assertEqual([self.opt(s, k) for k in ("claude", "rpid", "rkind")], ["", "", ""])
        self.assertIn(pane, {t["pane"] for t in server.ssh_state()["terms"]})

    def test_hand_no_swap(self):  # a terminal showing an older Claude never takes a newer Claude's session, nor a deck fork's
        boxes = set(); server.input_box = lambda key, wait=0, **k: "" if key in boxes else None
        a, pa = self.term(); ca = self.created(a); boxes.add(pa)
        self.claude(str(uuid.uuid4()), started=ca - 60)  # A's own Claude: started before A opened (a tmux attach), so it never fits
        f, pf = self.term(rcwd="/root/f", rkind="plain"); sf = str(uuid.uuid4()); self.claude(sf, cwd="/root/f", started=time.time())  # a fork, found by folder
        got = {x["pane"]: x["session"] for x in self.scan()}
        self.assertEqual(got, {pf: sf})  # folder matches come first: A, the only box, doesn't take the fork's
        server._RBOX[pa] -= 30  # A has shown its box for 30 s
        c, pc = self.term(); sc = str(uuid.uuid4()); self.claude(sc, started=time.time())  # a new Claude in a newer terminal C, its box not drawn yet
        self.assertEqual({x["pane"]: x["session"] for x in self.scan()}, {pf: sf})  # A is still the only box, but its box was there before this Claude started
        boxes.add(pc)
        self.assertEqual({x["pane"]: x["session"] for x in self.scan()}, {pf: sf, pc: sc})
        self.assertEqual((self.opt(a, "claude"), self.opt(c, "rkind")), ("", "hand"))
        (p, pp), (q, pq) = self.term(), self.term(); boxes |= {pp, pq}  # two new boxes and one new Claude that fits both: ambiguous, so neither
        self.claude(str(uuid.uuid4()), started=time.time())
        self.assertEqual({x["pane"]: x["session"] for x in self.scan()}, {pf: sf, pc: sc})
        self.assertEqual([self.opt(x, "claude") for x in (a, p, q)], ["", "", ""])

    def test_hand_two_fits(self):  # with two boxes on the host, a terminal that two Claudes fit takes neither; with one fit it takes it
        (p, pp), (q, pq) = self.term(), self.term(); server.input_box = lambda key, wait=0, **k: "" if key in (pp, pq) else None
        real = server.ssh_terms  # p opened 100 s before q
        server.ssh_terms = lambda: [{**t, "created": t["created"] - 100 * (t["session"] == p)} for t in real()]
        self.addCleanup(setattr, server, "ssh_terms", real)
        x1 = self.claude(str(uuid.uuid4()), started=time.time() - 50); s2 = str(uuid.uuid4()); self.claude(s2, started=time.time() - 40)  # both since p opened, before q
        self.assertEqual(self.scan(), [])
        x1.kill(); x1.wait()
        self.assertEqual([(x["pane"], x["session"]) for x in self.scan()], [(pp, s2)])

    def test_end_kills_rtmux(self):  # Stop ends the server's tmux session by the name it started with, not the id a /clear gave the chat
        real, scripts = server.ssh_run, []
        def spy(h, script, *a, **k): scripts.append(script); return real(h, script, *a, **k)
        server.ssh_run = spy; self.addCleanup(setattr, server, "ssh_run", real)
        for rt in (f"deck-{uuid.uuid4()}", "deck-x; tmux kill-server"):
            new = str(uuid.uuid4()); s, pane = self.term(claude=new, rcwd="/root/x", rkind="tmux", rtmux=rt)
            self.claude(new); self.scan(); scripts.clear()
            self.assertEqual(self.post("/api/end", {"pane": pane, "kill": True}), (200, {"ok": True}))
            kill = [x for x in scripts if "kill-session" in x]
            self.assertEqual(kill, [f"tmux kill-session -t ={rt}"] if rt[5:].count("-") == 4 else [])  # a tampered name is never sent
            self.assertFalse(any(new in x for x in kill))
            self.assertTrue(until(lambda: s not in T("list-sessions", "-F", "#{session_name}").split()))

    def test_no_master_fast(self):
        sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="tmux")
        p = self.claude(sid, status="busy"); self.scan()
        down = Path(TMP) / "down2"; down.touch(); os.environ["FAKE_SSH_DOWN"] = str(down); self.addCleanup(down.unlink)
        real, done, calls = server.ssh_run, threading.Event(), []
        def slow(*a, **k):  # no master: exit 255, here after a slow server's few seconds
            calls.append(1)
            try: time.sleep(2.5); return real(*a, **k)
            finally: done.set()
        server.ssh_run = slow; self.addCleanup(setattr, server, "ssh_run", real)
        server._RSCAN[self.hid][0] = 0  # the cache is stale: the next look asks the server again
        server._rch[0] = 0; t0 = time.time(); ch = server.chats()
        self.assertLess(time.time() - t0, 2)
        self.assertEqual(next(x for x in ch if x["pane"] == pane)["state"], "busy")
        time.sleep(0.5); self.rc(); self.assertEqual(len(calls), 1)  # one ask at a time per host, however long it takes
        self.assertTrue(done.wait(10)); time.sleep(0.2)
        self.assertEqual(next(x for x in self.rc() if x["pane"] == pane)["state"], "busy")  # the last good scan, under 60 s old
        self.assertEqual(self.opt(s, "rpid"), str(p.pid))  # a failed scan matches nothing and clears nothing
        server._RSCAN[self.hid][2] -= 61
        self.assertIsNone(next(x for x in self.rc() if x["pane"] == pane)["state"])

    def test_drop_no_push(self):
        sent, real = [], (server.push_all, server.push_subs)
        server.push_all = lambda msg, skip=(): sent.append(msg) or []; server.push_subs = lambda: [{}]
        self.addCleanup(lambda: (setattr(server, "push_all", real[0]), setattr(server, "push_subs", real[1]), server.WATCH.clear()))
        sf = self.home / ".claude/projects/-root-x"; sf.mkdir(parents=True)
        for status, drop in (("busy", "tmux"), ("waiting", "tmux"), ("busy", "plain"), ("busy", None)):  # plain: Claude ends with the connection
            T("kill-server"); server.WATCH.clear(); sent.clear()
            sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="tmux")
            (sf / f"{sid}.jsonl").write_text(line("user", "go", "/root/x") + line("assistant", "All done here.", "/root/x"))
            p = self.claude(sid, status=status); self.scan()
            server.watch_once(); server.WATCH[pane]["busy"] = time.time() - 30  # busy for 30 s
            if drop: os.kill(int(T("display", "-p", "-t", f"={s}:", "#{pane_pid}")), 9); until(lambda: T("display", "-p", "-t", f"={s}:", "#{pane_dead}") == "1")
            else: self.write(p.pid, sid, "/root/x", time.time(), "idle")
            if drop == "plain": p.kill(); p.wait()
            c = next(x for x in self.scan() if x["pane"] == pane)
            self.assertEqual((c["dropped"], c["state"]), (bool(drop), None if drop == "plain" else "idle" if not drop else status))
            server.watch_once()
            if drop:
                self.assertIsNone(server.attn(c), status)
                time.sleep(0.5); self.assertEqual(sent, [], status)
            else:  # the same chat, still connected, finishing: its reply is the news
                self.assertTrue(until(lambda: sent)); self.assertEqual(sent[0]["body"], "All done here.")

    def test_routes(self):
        sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="plain")
        self.claude(sid)
        st, d = self.get(f"/api/info/{sid}?pane={pane}")  # started, nothing said yet: no transcript, but Chat info (End, Rename) still opens
        self.assertEqual((st, d["session"], d["file"], d["agents"], d["pane"]), (200, sid, None, [], pane))  # file None: Chat info leaves out the Transcript row
        self.assertEqual(self.get(f"/api/info/{uuid.uuid4()}?pane={pane}")[0], 404)  # never for a session that isn't this pane's
        server._SYNC.clear()  # those asked the server just now: the next sync mustn't wait out the 1.5 s gap
        sf = self.home / ".claude/projects/-root-x" / f"{sid}.jsonl"; sf.parent.mkdir(parents=True)
        sf.write_text(line("user", "hi", "/root/x") + line("assistant", "hello", "/root/x"))
        self.scan()
        self.assertEqual(self.get(f"/api/session/{sid}")[0], 404)  # no host and no mirror: nothing to read
        st, d = self.get(f"/api/session/{sid}?host={self.hid}")
        self.assertEqual((st, [i["text"] for i in d["items"]]), (200, ["hi", "hello"]))
        mir = server.RMIR / self.hid / f"{sid}.jsonl"; before = mir.read_bytes()
        st, d = self.get(f"/api/info/{sid}?pane={pane}")
        self.assertEqual(st, 200)
        T("kill-session", "-t", f"={s}")  # no live pane: the title goes on the server's transcript, never the mirror
        for body in ({"session": sid, "name": "Server one", "claude": True, "host": self.hid}, {"session": sid, "name": "Server two", "claude": True}):
            self.assertEqual(self.post("/api/rename", body), (200, {"done": ["claude"]}))
            self.assertEqual(mir.read_bytes(), before)
            self.assertEqual(json.loads(sf.read_text().splitlines()[-1]), {"type": "custom-title", "customTitle": body["name"], "sessionId": sid})
        self.assertEqual(server.title_of(sf), "Server two")

    def made(self, pane):  # the ssh argv a pane was started or respawned with, and the session's remote chat options
        s = T("display", "-p", "-t", "%" + pane.split(".")[1], "#{session_name}")
        return s, {k: self.opt(s, k) for k in ("claude", "rcwd", "rkind", "rcmd", "rtmux")}

    def spawns(self):  # the argv of every respawn-pane the deck runs
        got, real = [], server.tm
        def tm(key, *a, **k):
            if a and a[0] == "respawn-pane": got.append(list(a[a.index("{P}") + 1:]))
            return real(key, *a, **k)
        server.tm = tm; self.addCleanup(setattr, server, "tm", real); return got

    def tmux_calls(self):  # the server-side tmux calls the stand-in recorded
        f = self.home / "tmux.log"
        return [c.split("\n") for c in f.read_text().split("\n\n") if c] if f.exists() else []

    def info(self, tmux, hid=None):  # what rinfo found on the server, as if asked just now
        server._RINFO[hid or self.hid] = (time.time(), {"engines": ["claude"], "tmux": tmux})

    def test_rstart_plain(self):
        self.info(False); runs, real = [], server.run
        server.run = lambda *a, **k: runs.append(a) or real(*a, **k); self.addCleanup(setattr, server, "run", real)
        pane, err = server.rstart(self.hid, "/root/x", "claude")
        self.assertIsNone(err)
        s, o = self.made(pane); u = o["claude"]
        self.assertRegex(u, server.SID_RE); self.assertEqual((o["rcwd"], o["rkind"], o["rtmux"]), ("/root/x", "plain", ""))
        inner = f"cd -- /root/x && exec claude --permission-mode default --session-id {u}"
        self.assertEqual(o["rcmd"], 'exec "${SHELL:-/bin/sh}" -lc ' + shlex.quote(inner))
        self.assertEqual(shlex.split(o["rcmd"]), ["exec", "${SHELL:-/bin/sh}", "-lc", inner])
        new = next(a for a in runs if "new-session" in a); argv = server.ssh_argv(self.h, [o["rcmd"]], tty=True)
        self.assertEqual(list(new[new.index("-n") + 2:new.index(";")]), argv)
        self.assertEqual(argv[argv.index("--") - 1:], ["-t", "--", "10.0.0.5", o["rcmd"]])
        self.assertNotIn("-t", server.ssh_argv(self.h))
        T("kill-session", "-t", f"={s}")  # its terminal holds u: a resume of u is refused while it's there
        for kw, want in (({"resume": u}, f"--resume {u}"), ({"resume": u, "fork": True, "perm": "plan", "model": "opus", "name": "A b;c"}, f"--permission-mode plan --resume {u} --fork-session --session-id ")):
            pane, err = server.rstart(self.hid, "~/a b", "claude", **kw); s, o = self.made(pane)
            inner = shlex.split(o["rcmd"])[3]
            self.assertTrue(inner.startswith("" if kw.get("fork") else self.rg(u)), inner); self.assertIn("cd -- \"$HOME\"/'a b' && exec claude ", inner); self.assertIn(want, inner)
            self.assertEqual(inner.count("--session-id"), int(bool(kw.get("fork"))))
            self.assertEqual(o["claude"] == u, not kw.get("fork"))  # a plain resume keeps its id; a fork's new one is known from the start
            if kw.get("fork"): self.assertTrue(inner.endswith(f"--session-id {o['claude']} --model=opus '--name=A bc'"), inner)
        self.assertEqual(server.rstart(self.hid, "/root/x", "rotate"), (None, "That engine isn't on this server."))
        self.assertEqual(server.rstart(self.hid, "x", "claude")[1], "That folder isn't valid.")
        self.assertEqual(server.rstart(self.hid, "/root/x", "claude", perm="nope")[1], "That chat's settings aren't valid.")
        self.assertEqual(server.rstart(self.hid, "/root/x", "claude", resume="../x")[1], "That chat's settings aren't valid.")
        server._RINFO.clear(); down = Path(TMP) / "down3"; down.touch(); os.environ["FAKE_SSH_DOWN"] = str(down); self.addCleanup(down.unlink)
        self.assertEqual(server.rstart(self.hid, "/root/x", "claude"), (None, "Open a terminal to this host first: the deck needs its connection."))
        self.assertEqual(self.post("/api/ssh/rnew", {"host": self.hid, "cwd": "/root/x", "engine": "claude"}), (400, {"error": "Open a terminal to this host first: the deck needs its connection."}))

    def test_rstart_tmux(self):
        self.info(True)
        st, d = self.post("/api/ssh/rnew", {"host": self.hid, "cwd": "/root/x", "engine": "claude"})
        self.assertEqual(st, 200)
        s, o = self.made(d["pane"]); u = o["claude"]; rt = f"deck-{u}"
        login = 'exec "${SHELL:-/bin/sh}" -lc ' + shlex.quote(f"cd -- /root/x && exec claude --permission-mode default --session-id {u}")
        self.assertEqual(o["rcmd"], f"tmux -u new-session -A -s {rt} -c /root/x {shlex.quote(login)} \\; set-option -t {rt} status off \\; set-option -t {rt} prefix None \\; set-option -t {rt} prefix2 None")
        self.assertEqual((o["rkind"], o["rtmux"], o["rcwd"]), ("tmux", rt, "/root/x"))
        self.assertEqual(until(self.tmux_calls), [["-u", "new-session", "-A", "-s", rt, "-c", "/root/x", login, ";", "set-option", "-t", rt, "status", "off", ";", "set-option", "-t", rt, "prefix", "None", ";", "set-option", "-t", rt, "prefix2", "None"]])  # as the server's tmux gets it; -u: UTF-8 whatever the server's locale, or Claude's box comes out as ACS lines and "_"
        self.assertEqual(self.opt(s, "ssh"), self.hid)

    def test_rinfo(self):
        b = self.home / "bin"; (self.home / ".profile").write_text(f'PATH="$HOME/bin:/usr/bin:/bin"\necho welcome to the server\n')
        for n in ("claude", "claude-local"): (b / n).write_text("#!/bin/sh\n"); (b / n).chmod(0o755)
        old = os.environ.get("SHELL"); os.environ["SHELL"] = "/bin/sh"; self.addCleanup(os.environ.__setitem__, "SHELL", old or "/bin/zsh")
        server._RINFO.clear()
        self.assertEqual(server.rinfo(self.h), {"engines": ["claude", "local"], "tmux": True})
        (b / "tmux").unlink(); (b / "claude").unlink()
        self.assertEqual(server.rinfo(self.h), {"engines": ["claude", "local"], "tmux": True})  # cached for 5 minutes
        server._RINFO[self.hid] = (time.time() - 301, server._RINFO[self.hid][1])
        self.assertEqual(self.get(f"/api/ssh/rinfo?host={self.hid}"), (200, {"engines": ["local"], "tmux": False}))

    def test_rhistory_route(self):
        self.assertEqual(self.get(f"/api/ssh/rhistory?host={self.hid}"), (200, {"history": []}))  # no transcripts on the server yet
        self.assertEqual(self.get("/api/ssh/rhistory?host=nope"), (400, {"error": "That host wasn't found."}))

    def test_rfolders_quoted(self):
        for d in ("b", "a", ".hidden", "a b; rm -rf ~/sub", "a b; rm -rf ~/sub/in"): (self.home / d).mkdir(parents=True, exist_ok=True)
        (self.home / "file").write_text("x")
        real, scripts = server.ssh_run, []
        def spy(h, script, *a, **k): scripts.append(script); return real(h, script, *a, **k)
        server.ssh_run = spy; self.addCleanup(setattr, server, "ssh_run", real)
        self.assertEqual(server.rfolders(self.h), [str(self.home / x) for x in ("a", "a b; rm -rf ~", "b", "bin")])
        self.assertEqual(server.rfolders(self.h, "~/a b; rm -rf ~"), [str(self.home / "a b; rm -rf ~/sub")])
        self.assertIn("find -L \"$HOME\"/'a b; rm -rf ~' -mindepth 1 -maxdepth 1 -type d ! -name '.*'", scripts[-1])
        self.assertTrue((self.home / "b").is_dir())
        (self.home / "linked").symlink_to(self.home / "b"); self.assertIn(str(self.home / "linked"), server.rfolders(self.h))  # as the Mac's own list shows them
        self.assertEqual(self.get(f"/api/ssh/rfolders?host={self.hid}&path={urllib.parse.quote(str(self.home / 'a b; rm -rf ~'))}"), (200, {"folders": [str(self.home / "a b; rm -rf ~/sub")]}))
        for bad in ("x", "a\nb", ""):
            with self.assertRaises(ValueError, msg=bad): server.rfolders(self.h, bad)
        self.assertEqual(self.get(f"/api/ssh/rfolders?host={self.hid}&path=~/nope")[0], 400)

    def kill(self, s):  # the link drops: ssh is killed (unless it has ended already)
        if T("display", "-p", "-t", f"={s}:", "#{pane_dead}") == "0": os.kill(int(T("display", "-p", "-t", f"={s}:", "#{pane_pid}")), 9)
        until(lambda: T("display", "-p", "-t", f"={s}:", "#{pane_dead}") == "1")

    def rg(self, sid): return "sh -c " + shlex.quote(server.RGUARD % sid) + " && "

    def test_reconnect_reuses_session(self):
        got = self.spawns()
        self.info(True); pane, _ = server.rstart(self.hid, "/root/x", "claude"); s, o = self.made(pane); u, rt = o["claude"], o["rtmux"]; self.assertTrue(until(self.tmux_calls))
        self.kill(s)
        for sid in (u, str(uuid.uuid4())):  # then after a /clear: the chat's current session, in the same server tmux session
            T("set-option", "-t", f"={s}:", "@deck_claude", sid); got.clear(); n = len(self.tmux_calls())
            self.assertEqual(self.post("/api/ssh/reconnect", {"pane": pane}), (200, {"ok": True}))
            login = 'exec "${SHELL:-/bin/sh}" -lc ' + shlex.quote(f"cd -- /root/x && exec claude --permission-mode default --resume {sid}")
            want = f"tmux has-session -t '={rt}' 2>/dev/null || {self.rg(sid)}tmux -u new-session -A -s {rt} -c /root/x {shlex.quote(login)} \\; set-option -t {rt} status off \\; set-option -t {rt} prefix None \\; set-option -t {rt} prefix2 None"
            self.assertEqual(got, [server.ssh_argv(self.h, [want], tty=True)])  # attached if it's there, else resumed: never --session-id again
            self.assertNotIn("--session-id", want)
            self.assertTrue(until(lambda: len(self.tmux_calls()) == n + 2)); self.assertEqual(self.tmux_calls()[-2][0], "has-session")
            self.assertEqual(self.tmux_calls()[-1][:6], ["-u", "new-session", "-A", "-s", rt, "-c"]); self.assertEqual(self.tmux_calls()[-1][7], login)
            self.kill(s)
        self.info(False); pane, _ = server.rstart(self.hid, "/root/x", "claude", perm="acceptEdits", effort="high"); s, o = self.made(pane)
        cur = str(uuid.uuid4()); T("set-option", "-t", f"={s}:", "@deck_claude", cur)  # a /clear since: the chat is now cur
        p = self.claude(cur); got.clear()
        self.assertEqual(self.post("/api/ssh/reconnect", {"pane": pane}), (400, {"error": "Claude is still running on the server."}))  # the quick answer from the scan
        self.assertEqual(got, [])
        p.kill(); p.wait()
        self.assertEqual(self.post("/api/ssh/reconnect", {"pane": pane}), (200, {"ok": True}))
        cmd = got[0][-1]; self.assertEqual(got[0], server.ssh_argv(self.h, [cmd], tty=True))
        self.assertEqual(shlex.split(cmd)[:3], ["exec", "${SHELL:-/bin/sh}", "-lc"])
        self.assertEqual(shlex.split(cmd)[3], f"{self.rg(cur)}cd -- /root/x && exec claude --permission-mode acceptEdits --effort=high --resume {cur}")
        s, pane = self.term(); got.clear()  # an ordinary terminal: a plain shell, as before
        self.assertEqual(self.post("/api/ssh/reconnect", {"pane": pane}), (200, {"ok": True})); self.assertEqual(got, [server.ssh_argv(self.h)])

    def test_resume_guard(self):  # every resume checks on the server, after sign-in, that no live Claude has the session: a stale scan can't start a second one
        b = self.home / "bin"; (b / "claude").write_text('#!/bin/sh\necho "CLAUDE RAN $*" | tee -a "$HOME/claude.ran"\n'); (b / "claude").chmod(0o755)
        (self.home / ".profile").write_text('PATH="$HOME/bin:/usr/bin:/bin"\n')
        old = os.environ.get("SHELL"); os.environ["SHELL"] = "/bin/sh"; self.addCleanup(os.environ.__setitem__, "SHELL", old or "/bin/zsh")
        R = str(uuid.uuid4()); live = self.home / f".claude/sessions/{os.getpid()}.json"  # this test's own pid answers kill -0
        def run(cmd): r = subprocess.run(server.ssh_argv(self.h, [cmd]), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30); return r.returncode, r.stdout
        for tmux in (False, True):
            self.info(tmux); pane, err = server.rstart(self.hid, "~", "claude", resume=R); s, o = self.made(pane)
            self.assertTrue(until(lambda: any(c[:2] == ["-u", "new-session"] for c in self.tmux_calls()) if tmux else T("display", "-p", "-t", f"={s}:", "#{pane_dead}") == "1"))  # the chat's own start has run
            if not tmux: self.assertIn("CLAUDE RAN", (self.home / "claude.ran").read_text())  # the server's stand-in claude, never the Mac's own
            self.assertIn(self.rg(R), o["rcmd"] if tmux else shlex.split(o["rcmd"])[3])
            for f in (self.home / "tmux.log", self.home / "tmux.has"): f.unlink(missing_ok=True)
            self.write(os.getpid(), R, str(self.home), time.time(), "idle")
            self.assertEqual(run(o["rcmd"]), (1, "Claude is still running on the server.\n"), tmux)  # no exec, no tmux session made: ssh ends with 1, so the chat shows as dropped
            self.assertEqual([c[0] for c in self.tmux_calls()], ["has-session"] if tmux else [])
            if tmux:  # the server's tmux session is there: attached, whatever runs in it
                (self.home / "tmux.has").touch(); self.assertEqual(run(o["rcmd"])[0], 0); self.assertEqual(self.tmux_calls()[-1][:3], ["-u", "new-session", "-A"])
                (self.home / "tmux.has").unlink()
            live.unlink()
            if not tmux: self.assertEqual(run(o["rcmd"]), (0, f"CLAUDE RAN --permission-mode default --resume {R}\n"))
            else: self.assertEqual(run(o["rcmd"])[0], 0); self.assertEqual(self.tmux_calls()[-1][:5], ["-u", "new-session", "-A", "-s", f"deck-{R}"])
            T("kill-session", "-t", f"={s}")  # the next start resumes R too
        self.info(False); pane, _ = server.rstart(self.hid, "~", "claude", resume=R, fork=True); s, o = self.made(pane)
        self.assertNotIn("sessionId", o["rcmd"])  # a fork may copy a running session
        self.assertNotIn("sessionId", self.made(server.rstart(self.hid, "~", "claude")[0])[1]["rcmd"])  # nor does a fresh chat need it

    def test_reattach_key_host(self):
        got = self.spawns(); pw, _ = server.ssh_host_save({"addr": "pi@10.0.0.6", "auth": "password", "name": "Pw"})
        self.info(True); self.info(True, pw["id"]); self.info(False, "x")
        (a, oa), (c, oc) = (self.made(server.rstart(h, "/root/x", "claude")[0]) for h in (self.hid, pw["id"]))
        self.info(False); b, ob = self.made(server.rstart(self.hid, "/root/x", "claude")[0])
        pa = "decktest." + T("display", "-p", "-t", f"={a}:", "#{pane_id}")[1:]
        self.assertTrue(until(lambda: len(self.tmux_calls()) == 2))
        for x in (a, b, c): self.kill(x)
        new = str(uuid.uuid4()); T("set-option", "-t", f"={a}:", "@deck_claude", new)  # a /clear before the drop
        server.reattach()
        login = 'exec "${SHELL:-/bin/sh}" -lc ' + shlex.quote(f"cd -- /root/x && exec claude --permission-mode default --resume {new}")
        rt = oa["rtmux"]; want = f"tmux has-session -t '={rt}' 2>/dev/null || {self.rg(new)}tmux -u new-session -A -s {rt} -c /root/x {shlex.quote(login)} \\; set-option -t {rt} status off \\; set-option -t {rt} prefix None \\; set-option -t {rt} prefix2 None"
        self.assertEqual(got, [server.ssh_argv(self.h, [want], batch=True, tty=True)])  # only the key host's tmux chat; never one that could ask for a password
        self.assertIn("BatchMode=yes", got[0]); self.assertEqual(got[0][got[0].index("--") - 1], "-t")
        self.assertTrue(until(lambda: T("display", "-p", "-t", f"={a}:", "#{pane_dead}") == "0"))
        self.kill(a)
        server.reattach(); self.assertEqual(len(got), 1)  # at most once per 30 s
        server._REATT[pa] -= 31; server.reattach(); self.assertEqual(len(got), 2)

    def test_normal_exit_closes(self):
        (a, pa), (b, pb), (c, pc) = (self.term(cmd=f"exit {n}", claude=str(uuid.uuid4()), rcwd="/root/x", rkind=k) for n, k in ((0, "plain"), (255, "tmux"), (0, "tmux")))
        t, pt = self.term(cmd="exit 0")  # an ordinary terminal that ended: kept, as in Stage 1
        until(lambda: all(T("display", "-p", "-t", f"={x}:", "#{pane_dead}") == "1" for x in (a, b, c, t)))
        ch = {x["pane"]: x for x in self.rc()}
        self.assertEqual(list(ch), [pb]); self.assertTrue(ch[pb]["dropped"])
        self.assertEqual(set(T("list-sessions", "-F", "#{session_name}").split()), {b, t})

    def test_dropped_host_scanned_slowly(self):  # a host whose chats have all dropped is asked at most every 30 s, not every 3 s
        s, pane = self.term(cmd="exit 255", claude=str(uuid.uuid4()), rcwd="/root/x", rkind="plain")
        until(lambda: T("display", "-p", "-t", f"={s}:", "#{pane_dead}") == "1")
        real, n = server.ssh_run, []
        server.ssh_run = lambda *a, **k: n.append(1) or real(*a, **k); self.addCleanup(setattr, server, "ssh_run", real)
        server._RSCAN[self.hid] = [time.time() - 10, [], 0]
        self.rc(); time.sleep(0.3); self.assertEqual(n, [])
        server._RSCAN[self.hid][0] -= 25; self.rc(); time.sleep(0.5); self.assertEqual(n, [1])
        T("kill-server"); self.term(claude=str(uuid.uuid4()), rcwd="/root/x", rkind="plain")  # a live chat: every 3 s again
        server._RSCAN[self.hid][0] = time.time() - 4; self.rc(); time.sleep(0.5); self.assertEqual(n, [1, 1])

    def repo(self):  # a git repo on the fake server (this Mac under its HOME): a modified file, a staged rename, untracked text, binary, symlink and an awkward name
        r = os.path.realpath(self.home / "repo"); g = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", r, *a], capture_output=True, check=True)
        os.makedirs(r); g("init", "-q")
        for n, t in {"README.md": "one\ntwo\n", "old.txt": "a\nb\nc\n"}.items(): Path(r, n).write_text(t)
        g("add", "-A"); g("commit", "-qm", "x")
        Path(r, "README.md").write_text("one\nTWO\nthree\n"); g("mv", "old.txt", "new.txt")
        Path(r, "notes.txt").write_text("x\ny\nz"); Path(r, "blob.bin").write_bytes(b"ab\0cd\n"); os.symlink("README.md", Path(r, "link"))
        Path(r, "a b;$(touch PWNED).txt").write_text("q\n"); os.makedirs(Path(r, "node_modules/x")); Path(r, "node_modules/x/readme.js").write_text("")
        return r

    def chat(self):  # a live remote chat in the deck
        sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd=str(self.home), rkind="plain"); self.claude(sid, cwd=str(self.home)); self.scan(); return pane

    def upload(self, pane, name, body):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=15)
        c.request("POST", f"/api/upload?pane={pane}&name={urllib.parse.quote(name)}", body, {"X-Deck-Token": server.TOK, "Content-Type": "application/octet-stream", "Sec-Fetch-Site": "same-origin"})
        r = c.getresponse(); return r.status, json.loads(r.read())

    def test_remote_changes(self):
        r = self.repo(); here = server.changes(r); there = server.changes(r, host=self.h)
        self.assertEqual(there, here)
        self.assertEqual({f["path"]: (f["st"], f["add"], f["del"]) for f in there["files"]},
                         {"README.md": (" M", 2, 1), "new.txt": ("R ", 0, 0), "notes.txt": ("??", 3, 0), "blob.bin": ("??", None, None), "link": ("??", 0, 0), "a b;$(touch PWNED).txt": ("??", 1, 0),
                          "node_modules/x/readme.js": ("??", 0, 0)})
        for f in here["files"]: self.assertEqual(server.change_diff(r, f["path"], host=self.h), server.change_diff(r, f["path"]), f["path"])
        self.assertFalse(list(Path(r).glob("PWNED")) or (self.home / "PWNED").exists())
        self.assertEqual(server.changes(str(self.home), host=self.h), {"error": "This folder isn't in a git repository."})
        down = Path(TMP) / "down"; down.touch(); os.environ["FAKE_SSH_DOWN"] = str(down); self.addCleanup(down.unlink, missing_ok=True)
        self.assertEqual(server.changes(r, host=self.h), {"error": "Open a terminal to this host first: the deck needs its connection."})

    def test_remote_changes_route(self):  # /api/changes for a remote chat's pane runs git on its server, in the server's folder, never on the Mac
        r = self.repo(); sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd=r, rkind="plain"); self.claude(sid, cwd=r); self.scan()
        self.assertEqual(server.chat_cwd(pane), (r, self.h))
        a, b = str(uuid.uuid4()), str(uuid.uuid4())  # by session id: the Mac's own transcript is local; a mirror's folder is its server's, never looked for on the Mac
        for f in (server.PROJ / "-x" / f"{a}.jsonl", server.RMIR / self.hid / f"{b}.jsonl"): f.parent.mkdir(parents=True, exist_ok=True); f.write_text(json.dumps({"type": "user", "cwd": r}, separators=(",", ":")) + "\n"); self.addCleanup(f.unlink)
        self.assertEqual((server.chat_cwd(a), server.chat_cwd(b)), ((r, None), (r, self.h)))
        (server.RMIR / "zz" / f"{b}.jsonl").parent.mkdir(exist_ok=True); os.replace(server.RMIR / self.hid / f"{b}.jsonl", server.RMIR / "zz" / f"{b}.jsonl"); self.addCleanup(os.replace, server.RMIR / "zz" / f"{b}.jsonl", server.RMIR / self.hid / f"{b}.jsonl")
        self.assertEqual(server.chat_cwd(b), (None, None))  # a host that has gone: nothing, not the Mac's folder of that name
        real, seen = server.ssh_run, []
        server.ssh_run = lambda h, script, *a, **k: seen.append(script) or real(h, script, *a, **k); self.addCleanup(setattr, server, "ssh_run", real)
        st, d = self.get(f"/api/changes/{pane}")
        self.assertEqual((st, d["root"], len(d["files"])), (200, r, 7))
        st, d = self.get(f"/api/changes/{pane}?file=notes.txt")
        self.assertEqual((st, d["path"], d["add"]), (200, "notes.txt", 3))
        self.assertTrue(seen)
        self.assertEqual(self.get("/api/changes/decktest.99999"), (200, {"error": "This chat's folder isn't known."}))

    def test_remote_files(self):
        r = self.repo(); server._files.clear()
        got = server.files(r, "read", host=self.h)
        self.assertIn("README.md", got)
        self.assertFalse([p for p in got if p.startswith((".git", "node_modules")) or "/.git" in p or "node_modules" in p], got)
        self.assertEqual(server.files(r, "zzz-none", host=self.h), [])
        sid = str(uuid.uuid4()); s, pane = self.term(claude=sid, rcwd=r, rkind="plain"); self.claude(sid, cwd=r); self.scan()
        st, d = self.get(f"/api/files?pane={pane}&q=notes")
        self.assertEqual((st, d["files"]), (200, ["notes.txt"]))

    def test_upload_to_remote_chat(self):
        pane = self.chat(); png = b"\x89PNG\r\n\x1a\n" + os.urandom(200); before = set(server.UPL.glob("*-*-*/*"))  # other files' uploads stay
        st, d = self.upload(pane, "shot.png", png)
        self.assertEqual(st, 200, d)
        self.assertTrue(d["path"].startswith(str(self.home) + "/.cache/session-deck/uploads/"), d)
        self.assertEqual((d["kind"], d["name"], d["size"], d["remote"]), ("image", "shot.png", len(png), True))
        self.assertEqual(Path(d["path"]).read_bytes(), png)
        self.assertIn(d["path"], server.RUPL[pane])
        st, d = self.upload(pane, "notes", b"plain words\n")  # the chat filter names it, as for a local chat
        self.assertEqual((st, d["kind"], d["name"]), (200, "file", "notes")); self.assertTrue(d["path"].endswith("/notes.txt"), d)
        st, d = self.upload(pane, "backup.tar.gz", b"\x1f\x8b\x08\x00" + os.urandom(300) + b"\x00")
        self.assertEqual(st, 415, d)
        self.assertEqual(set(server.UPL.glob("*-*-*/*")), before)  # the Mac keeps no copy

    def test_send_remote_files(self):
        pane = self.chat(); sent = []
        real = server.deliver; server.deliver = lambda p, text, imgs=(), *_: sent.append((p, text, list(imgs))); self.addCleanup(setattr, server, "deliver", real)
        img, doc = "/srv/home/.cache/session-deck/uploads/d/shot.png", "/srv/home/.cache/session-deck/uploads/d/report.pdf"
        server.RUPL[pane] = {img: ("shot.png", 2048), doc: ("Report.pdf", 3 << 20)}
        for fs in (["/etc/passwd"], [img, "/etc/passwd"], "x", [5], [img] * 21):
            self.assertEqual(self.post("/api/send", {"pane": pane, "text": "hi", "files": fs}), (400, {"error": "files"}), fs)
        self.assertEqual(sent, [])
        st, d = self.post("/api/send", {"pane": pane, "text": "look", "files": [img, doc]})
        self.assertEqual(st, 200, d)
        self.assertEqual(sent, [(pane, f"look\n\nAttached: {doc} (Report.pdf, 3.0 MB)", [img])])
        a = server.UPL / time.strftime("%Y-%m-%d") / "a.png"; a.parent.mkdir(parents=True, exist_ok=True); a.write_bytes(b"x"); self.addCleanup(a.unlink)
        self.assertEqual(self.post("/api/send", {"pane": pane, "text": "hi", "files": [str(a)]}), (400, {"error": "files"}))  # a Mac upload never goes to a remote chat

    def test_get_by_host(self):
        (self.home / "out.pdf").write_bytes(b"%PDF-1 x")
        st, d = self.post("/api/ssh/get", {"host": self.hid, "path": "~/out.pdf"})
        self.assertEqual((st, d["name"]), (200, "out.pdf"), d)
        self.assertTrue(d["url"])
        st, d = self.post("/api/ssh/get", {"host": self.hid, "path": str(self.home / "out.pdf")})
        self.assertEqual((st, d["name"]), (200, "out.pdf"), d)
        self.assertEqual(self.post("/api/ssh/get", {"host": "nope", "path": "~/out.pdf"}), (400, {"error": "That terminal or host has gone."}))
        self.assertEqual(self.post("/api/ssh/get", {"host": self.hid, "path": "a\nb"}), (400, {"error": "That path or address isn't valid."}))


    # the final review's fixes
    def test_no_tmux_prefix(self):  # the key bar's Ctrl-B is Claude's: the server's tmux has no prefix, so it never swallows the next key
        rt, u = f"deck-{uuid.uuid4()}", str(uuid.uuid4())
        cmd = server.rcmd("/root/x", ["claude", "--permission-mode", "default", "--resume", u], rt)
        w = shlex.split(cmd); i = w.index("new-session")
        self.assertEqual(w[i + 7:], [";", "set-option", "-t", rt, "status", "off", ";", "set-option", "-t", rt, "prefix", "None", ";", "set-option", "-t", rt, "prefix2", "None"])
        self.assertTrue(w[0] == "tmux" and "has-session" in w)  # attached (-A) or new, the options follow either way
        real = server.tm; server.tm = lambda key, *a, **k: cmd + "\n" if "#{@deck_rcmd}" in a else real(key, *a, **k); self.addCleanup(setattr, server, "tm", real)
        self.assertEqual(server.rresume({"pane": "decktest.1", "claude": u, "rkind": "tmux", "rtmux": rt, "rcwd": "/root/x"}), cmd)  # read back for a reconnect

    def test_bypass_sandboxed(self):  # Claude refuses bypass as root unless IS_SANDBOX is set: a bypass chat sets it, a resume keeps it, others never do
        u = str(uuid.uuid4())
        cmd = server.rcmd("/root/x", ["claude", "--dangerously-skip-permissions", "--resume", u])
        self.assertIn(" && export IS_SANDBOX=1 && cd -- /root/x && exec claude ", shlex.split(cmd)[3])
        self.assertNotIn("IS_SANDBOX", server.rcmd("/root/x", ["claude", "--permission-mode", "default", "--resume", u]))
        b = self.home / "bin"; b.mkdir(exist_ok=True); (b / "claude").write_text('#!/bin/sh\necho "SANDBOX=$IS_SANDBOX"\n'); (b / "claude").chmod(0o755)
        r = subprocess.run(["sh", "-c", shlex.split(server.rcmd("~", ["claude", "--dangerously-skip-permissions"]))[3]], capture_output=True, text=True,
                           env={**os.environ, "HOME": str(self.home), "PATH": f"{b}:{os.environ['PATH']}"})
        self.assertEqual(r.stdout, "SANDBOX=1\n")
        real = server.tm; server.tm = lambda key, *a, **k: cmd + "\n" if "#{@deck_rcmd}" in a else real(key, *a, **k); self.addCleanup(setattr, server, "tm", real)
        self.assertEqual(server.rresume({"pane": "decktest.1", "claude": u, "rkind": "plain", "rtmux": "", "rcwd": "/root/x"}), cmd)

    def test_resume_open_refused(self):  # a session already in a deck terminal (live or dropped) never gets a second Claude from New chat
        self.info(False); R = str(uuid.uuid4())
        pane, err = server.rstart(self.hid, "/root/x", "claude", resume=R); self.assertIsNone(err)
        n = len(T("list-sessions", "-F", "#{session_name}").split())
        self.assertEqual(server.rstart(self.hid, "/root/x", "claude", resume=R), (None, "That chat is open in the deck: use Resume on it."))
        self.assertEqual(self.post("/api/ssh/rnew", {"host": self.hid, "cwd": "/root/x", "engine": "claude", "resume": R}), (400, {"error": "That chat is open in the deck: use Resume on it."}))
        self.assertEqual(len(T("list-sessions", "-F", "#{session_name}").split()), n)
        s, _ = self.made(pane); self.kill(s)
        self.assertEqual(server.rstart(self.hid, "/root/x", "claude", resume=R)[1], "That chat is open in the deck: use Resume on it.")  # dropped: Resume (Reconnect) is its way back
        self.assertIsNone(server.rstart(self.hid, "/root/x", "claude", resume=R, fork=True)[1])  # a fork gets its own id
        T("kill-session", "-t", f"={s}"); self.assertIsNone(server.rstart(self.hid, "/root/x", "claude", resume=R)[1])

    def test_dead_pane_no_steal(self):  # a dropped terminal and a live one with the same session: the live one is matched
        sid = str(uuid.uuid4()); d, pd = self.term(cmd="exit 255", claude=sid, rcwd="/root/x", rkind="tmux"); l, pl = self.term(claude=sid, rcwd="/root/x", rkind="tmux")
        until(lambda: T("display", "-p", "-t", f"={d}:", "#{pane_dead}") == "1")
        real = server.ssh_terms  # the dead one is older, so it comes first
        server.ssh_terms = lambda: [{**t, "created": t["created"] - 5 * (t["session"] == d)} for t in real()]; self.addCleanup(setattr, server, "ssh_terms", real)
        p = self.claude(sid, status="busy"); ch = {x["pane"]: x for x in self.scan()}
        self.assertEqual((self.opt(l, "rpid"), self.opt(d, "rpid")), (str(p.pid), ""))
        self.assertEqual((ch[pl]["state"], ch[pl]["dropped"], ch[pd]["dropped"]), ("busy", False, True))

    def test_local_poll_light(self):  # a local chat's 1 s status poll never lists SSH terminals or remote chats
        s, pane = self.term(claude=str(uuid.uuid4()), rcwd="/root/x", rkind="plain"); self.claude(self.opt(s, "claude")); self.scan()
        T("new-session", "-d", "-s", "local", "-x", "80", "-y", "24", "cat"); lp = "decktest." + T("display", "-p", "-t", "=local:", "#{pane_id}")[1:]
        n, old = [], {k: getattr(server, k) for k in ("live_sessions", "ssh_terms", "remote_chats", "accounts")}; self.addCleanup(lambda: [setattr(server, k, v) for k, v in old.items()])
        server.live_sessions = lambda: [{"pane": lp, "plan": "max", "pinned": True}]; server.accounts = lambda: []
        server.ssh_terms = lambda: n.append("ssh_terms") or old["ssh_terms"](); server.remote_chats = lambda: n.append("remote_chats") or old["remote_chats"]()
        self.assertTrue(server.valid_pane(lp))
        st, d = self.get(f"/api/status/{lp}")
        self.assertEqual((st, d["plan"], d["pinned"], n), (200, "max", True, []))
        self.assertTrue(server.valid_pane(pane)); self.assertEqual(self.get(f"/api/status/{pane}")[0], 200); self.assertIn("remote_chats", n)  # a remote chat: found after the Mac's own
        server.remote_chats = old["remote_chats"]; n.clear(); server._rch[0] = 0
        server.remote_chats(); server.remote_chats(); self.assertEqual(n, ["ssh_terms"])  # kept for a second
        server._live[0] = server._rch[0] = 0; server.remote_chats(); self.assertEqual(n, ["ssh_terms"] * 2)  # and cleared with the Mac's own list

    def test_password_prompt_dropped(self):  # ssh waiting for a password: the chat is dropped, so nothing typed reaches the prompt
        sid = str(uuid.uuid4()); s, pane = self.term(cmd="printf '%s' \"root@h's password: \"; exec cat", claude=sid, rcwd="/root/x", rkind="tmux")
        self.claude(sid); until(lambda: "password" in T("capture-pane", "-p", "-t", f"={s}:"))
        c = next(x for x in self.scan() if x["pane"] == pane)
        self.assertEqual((c["dropped"], c["session"]), (True, sid))
        typed, real = [], server.tm
        server.tm = lambda key, *a, **k: (typed.append(a[0]) if a[0] in ("send-keys", "paste-buffer", "load-buffer") else None) or real(key, *a, **k); self.addCleanup(setattr, server, "tm", real)
        no = (409, {"error": "This chat isn't connected. Reconnect it first."})
        self.assertEqual(self.post("/api/key", {"pane": pane, "key": "Enter"}), no)
        self.assertEqual(self.post("/api/send", {"pane": pane, "text": "hunter2"}), no)
        self.assertEqual(self.post("/api/rename", {"pane": pane, "session": sid, "name": "x", "claude": True}), (200, {"done": []}))  # the server's transcript, never typed (none here yet)
        self.assertEqual(typed, [])
        self.assertEqual(self.post("/api/end", {"pane": pane}), (200, {"ok": True}))  # End on a dropped chat closes it: /exit would reach the prompt
        self.assertEqual(typed, []); self.assertTrue(until(lambda: s not in T("list-sessions", "-F", "#{session_name}").split()))
        T("kill-server"); s, pane = self.term(claude=sid, rcwd="/root/x", rkind="tmux"); self.scan()  # connected, but Claude's box isn't showing: no /rename typed
        self.assertFalse(next(x for x in self.rc() if x["pane"] == pane)["dropped"])
        self.assertEqual(self.post("/api/rename", {"pane": pane, "session": sid, "name": "x", "claude": True})[0], 409); self.assertEqual(typed, [])
        server.input_box = lambda key, wait=0, **k: ""
        self.assertEqual(self.post("/api/rename", {"pane": pane, "session": sid, "name": "x", "claude": True}), (200, {"done": ["claude"]})); self.assertIn("paste-buffer", typed)

    def test_kind_filtered(self):  # an SDK or -p run on the server is never a chat's, by folder, by id or by hand
        s, pane = self.term(rcwd="/root/x", rkind="plain"); sid = str(uuid.uuid4()); d, pd = self.term(claude=sid, rcwd="/root/y", rkind="plain")
        h, ph = self.term(); server.input_box = lambda key, wait=0, **k: "" if key == ph else None
        for k, x in (("sdk", str(uuid.uuid4())), ("print", sid), ("sdk-cli", str(uuid.uuid4()))):
            p = subprocess.Popen(["sleep", "600"]); self.addCleanup(lambda p=p: (p.kill(), p.wait()))
            (self.home / f".claude/sessions/{p.pid}.json").write_text(json.dumps({"pid": p.pid, "sessionId": x, "cwd": "/root/x", "startedAt": int(time.time() * 1000), "status": "busy", "kind": k}))
        self.assertEqual([x["state"] for x in self.scan()], [None])  # the deck chat is listed, with no Claude of its own
        self.assertEqual(server.rscan(self.h), [])
        self.assertEqual([self.opt(x, "rpid") for x in (s, d, h)], ["", "", ""]); self.assertEqual((self.opt(s, "claude"), self.opt(h, "claude")), ("", ""))
        server.rmatch(self.hid, [{"pid": 1, "sessionId": sid, "cwd": "/root/x", "startedAt": 0, "status": "idle", "kind": "sdk"}])
        self.assertEqual(self.opt(d, "rpid"), "")

    def test_rmatch_one_at_a_time(self):  # two hosts' scans never match at once, and a host's next ask waits for its match to finish
        h2, _ = server.ssh_host_save({"addr": "pi@10.0.0.7", "auth": "key", "name": "Two"}); now, most, seen, real = [0], [0], [], server.rmatch
        def slow(hid, items):
            now[0] += 1; most[0] = max(most[0], now[0]); seen.append(server._RSCAN[hid][0])
            time.sleep(0.4); now[0] -= 1
        server.rmatch = slow; self.addCleanup(setattr, server, "rmatch", real)
        ts = [threading.Thread(target=server.rscan, args=(h,)) for h in (self.h, h2)]; [t.start() for t in ts]; [t.join(10) for t in ts]
        self.assertEqual((most[0], seen), (1, [float("inf")] * 2))  # still "asking" while it matches: no second ask overlaps it
        self.assertTrue(all(time.time() - server._RSCAN[h][0] < 1 for h in (self.hid, h2["id"])))


class InstallTmux(unittest.TestCase):
    """Install tmux on a server: RTMUX_SH with stand-in package managers on a PATH of their own (this Mac's login PATH has tmux)."""
    def setUp(self):
        self.b = Path(tempfile.mkdtemp()); self.log = self.b / "log"
        for t in ("/usr/bin/env", "/bin/chmod"): os.symlink(t, self.b / Path(t).name)  # what the stand-ins themselves use

    def tool(self, name, body):
        (self.b / name).write_text("#!/bin/sh\n" + body + "\n"); (self.b / name).chmod(0o755)

    def run_sh(self, uid=0, sudo=None):
        self.tool("id", f"echo {uid}")
        if sudo is not None: self.tool("sudo", f'[ "$1 $2" = "-n true" ] && exit {0 if sudo else 1}; echo "sudo $*" >> "{self.log}"; shift; exec "$@"')
        r = subprocess.run(["/bin/sh", "-c", server.RTMUX_SH], capture_output=True, text=True, env={"PATH": str(self.b)})
        return r.returncode, r.stderr.strip().splitlines()[-1:] , self.log.read_text().splitlines() if self.log.exists() else []

    def apt(self, ok=True):
        self.tool("apt-get", f'echo "apt-get $* $DEBIAN_FRONTEND" >> "{self.log}"; [ "$1" = install ] || exit 0; '
                  + (f'printf "#!/bin/sh\\n" > "{self.b}/tmux"; chmod +x "{self.b}/tmux"' if ok else 'echo "W: a warning" >&2; echo "E: Unable to locate package tmux" >&2; exit 100'))

    def test_root_apt(self):
        self.apt(); self.assertEqual(self.run_sh(), (0, [], ["apt-get update -qq noninteractive", "apt-get install -y -qq tmux noninteractive"]))

    def test_sudo_without_password(self):
        self.apt(); code, err, log = self.run_sh(uid=1000, sudo=True)
        self.assertEqual((code, log[0], log[-1]), (0, "sudo -n env DEBIAN_FRONTEND=noninteractive apt-get update -qq", "apt-get install -y -qq tmux noninteractive"))

    def test_needs_a_password(self):
        self.apt()
        for sudo in (False, None):  # sudo that asks, or no sudo at all
            self.assertEqual(self.run_sh(uid=1000, sudo=sudo), (3, ["Installing tmux needs root, and sudo here asks for a password: install it in a terminal."], []))

    def test_no_package_manager(self):
        self.assertEqual(self.run_sh()[:2], (4, ["This server has no package manager the deck knows (apt, dnf, yum, apk, pacman, zypper, brew)."]))

    def test_failure_says_why(self):  # the package manager's last line, not its first warning, reaches the page
        self.apt(ok=False); self.assertEqual(self.run_sh()[:2], (100, ["E: Unable to locate package tmux"]))
        ssh_run = server.ssh_run; self.addCleanup(setattr, server, "ssh_run", ssh_run)
        for rc, err, want in ((100, b"W: a warning\nE: Unable to locate package tmux\n", "E: Unable to locate package tmux"), (255, b"", "Open a terminal to this host first: the deck needs its connection.")):
            server.ssh_run = lambda *a, **k: subprocess.CompletedProcess([], rc, b"", err)
            with self.assertRaises(RuntimeError) as e: server.ssh_install_tmux({"id": "x"})
            self.assertEqual(str(e.exception), want)

    def test_already_there(self):
        self.tool("tmux", ""); self.assertEqual(self.run_sh(), (0, [], []))


class StartArgs(unittest.TestCase):
    """claude_args is start()'s own checks and flags, factored out: a local chat's argv is exactly what it was."""
    def test_claude_args_same(self):
        d = Path(os.path.realpath(tempfile.mkdtemp())); cwd = d / "proj"; cwd.mkdir(); R = "0b9d5a0e-1c2d-4e5f-8a9b-0c1d2e3f4a5b"
        old = {k: getattr(server, k) for k in ("HOME", "engine_exe", "accounts", "run", "sockets")}; self.addCleanup(lambda: [setattr(server, k, v) for k, v in old.items()])
        runs = []
        server.HOME, server.engine_exe, server.accounts = d, lambda e: f"/bin/{e}", lambda: [{"name": "a1"}]
        server.run = lambda *a, **k: runs.append(a) or "%7\n"; server.sockets = lambda: ["decktest"]
        os.environ.pop("DECK_DRYRUN", None); os.environ.pop("CODEX_HOME", None); guard()
        (d / ".codex").mkdir(); lv = lambda *e: [{"effort": x} for x in e]  # Codex's own model cache: only "list" models are offered
        (d / ".codex/models_cache.json").write_text(json.dumps({"models": [
            {"slug": "gpt-b", "display_name": "GPT B", "visibility": "list", "priority": 2, "supported_reasoning_levels": lv("low", "high", "persistent")},
            {"slug": "gpt-a", "display_name": "GPT A", "visibility": "list", "priority": 1, "supported_reasoning_levels": lv("low", "high")},
            {"slug": "gpt-h", "visibility": "hide", "supported_reasoning_levels": lv("low")}]}))
        self.assertEqual(server.codex_models(), [{"id": "gpt-a", "name": "GPT A"}, {"id": "gpt-b", "name": "GPT B"}])
        table = [
            (dict(engine="claude", resume=None), ["/bin/claude", "--dangerously-skip-permissions"], "proj"),
            (dict(engine="rotate", resume=R, fork=True, perm="plan", model="opus", effort="high", name="  My   chat!\t", account="a1"),
             ["/bin/rotate", "--account", "a1", "--permission-mode", "plan", "--resume", R, "--fork-session", "--model=opus", "--effort=high", "--name=My chat"], "My chat"),
            (dict(engine="local", resume=None, perm="acceptEdits", model="sonnet", effort="low", name="-x (y)-", worktree=True, system="be brief"),
             ["/bin/local", "--permission-mode", "acceptEdits", "--effort=low", "--name=x (y)", "--append-system-prompt", "be brief"], "x (y)"),
            (dict(engine="local", resume=None), ["/bin/local", "--dangerously-skip-permissions"], "proj (local)"),
            (dict(engine="claude", resume=None, fork=True, perm="default", model="claude-opus-4-1"), ["/bin/claude", "--permission-mode", "default", "--model=claude-opus-4-1"], "proj"),
            (dict(engine="claude", resume=R, perm="auto"), ["/bin/claude", "--permission-mode", "auto", "--resume", R], "proj"),
            (dict(engine="codex", resume=None), ["/bin/codex", "--dangerously-bypass-approvals-and-sandbox"], "proj (codex)"),
            (dict(engine="codex", resume=None, perm="plan", name="n", worktree=True), ["/bin/codex", "--sandbox", "read-only"], "n"),
            (dict(engine="codex", resume=None, model="gpt-b"), ["/bin/codex", "--dangerously-bypass-approvals-and-sandbox", "-m", "gpt-b"], "proj (codex)"),
            (dict(engine="codex", resume=None, perm="auto"), ["/bin/codex", "--approve-for-me"], "proj (codex)"),
        ]
        for kw, argv, name in table:
            runs.clear(); self.assertEqual(server.start(str(cwd), **kw), "decktest.7", kw)
            a = runs[-1]; self.assertEqual(a[-3:-1], ("zsh", "-lc"), kw); self.assertEqual(shlex.split(a[-1]), ["cd", "--", str(cwd), "&&", *argv], kw); self.assertEqual(a[a.index("-n") + 1], name, kw)
        for kw in (dict(engine="claude", resume="nope"), dict(engine="claude", resume=None, perm="root"), dict(engine="claude", resume=None, model="gpt"),
                   dict(engine="claude", resume=None, effort="huge"), dict(engine="claude", resume=None, account="a1"), dict(engine="rotate", resume=None, account="zz"), dict(engine="other", resume=None),
                   dict(engine="codex", resume=R), dict(engine="codex", resume=None, account="a1"), dict(engine="codex", resume=None, system="x"), dict(engine="codex", resume=None, perm="root"),
                   dict(engine="codex", resume=None, model="opus"), dict(engine="codex", resume=None, model="gpt-h"), dict(engine="codex", resume=None, model="gpt-b", effort="high"),
                   dict(engine="codex", resume=None, effort="high"), dict(engine="codex", resume=None, effort="$(x)")):  # effort needs -c, which drops Codex's
            # shared background server, and then its commands fail ("gRPC code-mode host timed out"), so the deck never sets it
            runs.clear(); self.assertIsNone(server.start(str(cwd), **kw), kw); self.assertEqual(runs, [], kw)
        self.assertIsNone(server.start(str(d.parent), "claude", None))  # outside HOME
        self.assertEqual(server.claude_args("local", "plan", "opus", None, "n", R, True, "1" * 36), ["--permission-mode", "plan", "--resume", R, "--fork-session", "--session-id", "1" * 36, "--name=n"])
        self.assertIsNone(server.claude_args("claude", "bypass", None, None, None, "x", False))


class CodexScreen(unittest.TestCase):
    """A Codex chat's state comes from its screen: working while it shows "esc to interrupt", waiting while a numbered choice is up."""
    def test_states(self):
        old = server.tm; self.addCleanup(setattr, server, "tm", old)
        bar = "\u203a Ask Codex to do anything\n  GPT-6.2-Sol high \u00b7 ~/x\n"
        for screen, working, state in (("\u2022 pong\n" + bar, False, None),
                                       ("\u2022 Working (3s \u2022 esc to interrupt)\n" + bar, True, None),
                                       ("\u203a 1. Trust and continue\n  2. Back\n" + bar, False, None),  # a numbered list in the chat
                                       ("\x1b[1m  Run this command?\x1b[0m\n\u203a \x1b[7m1. Yes, proceed\x1b[0m\n\n  Press enter to confirm or esc to cancel\n", False, "waiting")):
            server.tm = lambda *a, s=screen: s
            sc = server.codex_screen("decktest.1")
            self.assertEqual((sc["working"], sc["state"], sc["menu"]), (working, state, None), screen)
            if state: self.assertEqual(server.attn({"pane": "decktest.1", **sc}), "needs")  # so it gets a "Needs you" notification


URL = ("https://claude.com/cai/oauth/authorize?code=true&client_id=9d1c250a-e61b-44d9-88ed-5944d1962f5e&response_type=code&redirect_uri=https%3A%2F%2F"
       "platform.claude.com%2Foauth%2Fcode%2Fcallback&scope=user%3Aprofile+user%3Ainference&code_challenge=XdEx9BSD4d1CVFTgV6ZSgy5cWaGm5yK3CJZxAdfbio8"
       "&code_challenge_method=S256&state=5hys7WlPhcVy2ng6J9lb-lGOvvvLNiSEkIzaVxYJzvU")
def wrap(u, w=52): return "\n".join(u[i:i + w] for i in range(0, len(u), w))
BOX = " ╭" + "─" * 40 + "╮\n │" + " " * 40 + "│\n ╰" + "─" * 40 + "╯\n"
# Claude Code 2.1.327's sign-in screens, as the pane shows them: /login in a chat (after "c" copied the link), and a signed-out start
CODE_CHAT = ("▎ Using Opus 5.5 (from .claude/settings.json) ·\n▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔\n  Login\n\n  Browser didn't open? Use the URL below to sign\n  in\n"
             "  (Sent via OSC 52 · select the URL manually if\n  paste fails)\n\n" + wrap(URL) + "\n\n  Hold Shift (Option in iTerm2, Fn in\n"
             "  Terminal.app) while selecting to use your\n  terminal's native copy\n\n  Paste code here if prompted\n" + BOX + "\n  Esc to cancel\n")
CODE_START = (" Welcome to Claude Code v2.1.327\n\n Browser didn't open? Use the URL below to sign in (c to\n copy)\n\n" + wrap(URL, 56) +
              "\n\n Paste code here if prompted\n" + BOX + "\n Esc to go back\n")
ERROR = (" Welcome to Claude Code v2.1.327\n\n OAuth error: That code wasn't accepted. It may be\n incomplete, expired, already used, or from an earlier\n"
         " sign-in attempt. Sign in again to get a new code.\n\n\n Press Enter to retry. (Esc to continue without logging\n in)\n")
DONE = " Welcome to Claude Code v2.1.327\n\n Login successful. Press Enter to continue…\n"
METHOD = (" Welcome to Claude Code v2.1.327\n\n Claude Code can be used with your Claude subscription\n or billed based on API usage through your Console\n account.\n\n"
          " Select login method:\n\n ❯ 1. Claude account with subscription · Individual,\n      Team, or Enterprise\n   2. Anthropic Console account · API usage billing\n"
          "   3. 3rd-party platform · Bedrock, Microsoft Foundry,\n      Google Vertex AI\n")


class Login(unittest.TestCase):
    def test_code_screens(self):
        for scr in (CODE_CHAT, CODE_START):
            self.assertEqual(server.login_screen(scr), {"step": "code", "url": URL, "text": ""})
            self.assertIsNone(server.parse_menu(scr))

    def test_url_cut_off_the_top(self):  # no start of the link on screen: no link, rather than part of one
        cut = CODE_CHAT.split("https://")[0] + wrap(URL).split("\n", 2)[2] + "\n\n  Paste code here if prompted\n" + BOX + "\n  Esc to cancel\n"
        self.assertEqual(server.login_screen(cut)["url"], None)

    def test_lookalike_host(self):
        for bad in ("https://evil.example/oauth/authorize?x=1", "https://claude.com.evil.example/oauth/authorize?x=1", "http://claude.com/oauth/authorize?x=1",
                    "https://evilclaude.com/oauth/authorize?x=1"):
            self.assertIsNone(server.login_screen(CODE_START.replace(wrap(URL, 56), bad))["url"], bad)
        self.assertEqual(server.login_screen(CODE_START.replace(wrap(URL, 56), "https://platform.claude.com/oauth/authorize?x=1"))["url"], "https://platform.claude.com/oauth/authorize?x=1")

    def test_error_and_done(self):
        self.assertEqual(server.login_screen(ERROR), {"step": "error", "url": None, "text": "OAuth error: That code wasn't accepted. It may be incomplete, expired, "
                         "already used, or from an earlier sign-in attempt. Sign in again to get a new code."})
        self.assertEqual(server.login_screen(DONE)["step"], "done")

    def test_not_a_sign_in(self):
        self.assertIsNone(server.login_screen("❯ hello\n\nClaude said: paste code here if prompted, then OAuth error: x\n"))
        rule = "─" * 50
        chat = "● Here is the screen:\n\n" + CODE_START + "\n" + rule + "\n❯ \n" + rule + "\n  ⏵⏵ accept edits on\n\n"  # a chat quoting it: its own box is last
        self.assertIsNone(server.login_screen(chat))
        self.assertIsNone(server.login_screen(chat.replace("Paste code here if prompted\n" + BOX + "\n Esc to go back\n", "Paste code here if prompted\n\n")))

    def test_code_box_with_text(self):  # a long code already in the box wraps it over several lines
        scr = CODE_START.replace(BOX, " ╭" + "─" * 40 + "╮\n │ abcdefghijklmnopqrstuvwxyzabcdefghijklmn │\n │ opqrstuvwxyz                             │\n │ 0123                                     │\n ╰" + "─" * 40 + "╯\n")
        self.assertEqual(server.login_screen(scr)["url"], URL)

    def test_method_is_a_question(self):
        m = server.parse_menu(METHOD)
        self.assertEqual((m["question"], [o["label"] for o in m["options"]], m["selected"], m["mode"]),
                         ("Select login method:", ["Claude account with subscription · Individual,", "Anthropic Console account · API usage billing",
                                                   "3rd-party platform · Bedrock, Microsoft Foundry,"], 0, "arrows"))
        self.assertIsNone(server.login_screen(METHOD))


# Claude Code 2.1.330's /model picker, as the pane shows it
MODEL = ("\u2594" * 40 + "\n  Select model\n  Your pick is the default for new sessions. For other models, use --model.\n\n"
         "    1.  Default (recommended)  Opus 5.5 \u00b7 Best for everyday, complex tasks\n  \u276f 2.  Opus 5.5 \u2714             For complex work and everyday tasks\n"
         "    3.  Fable 5.2              For your toughest challenges\n    4.  Sonnet 5.5             Most efficient for simpler tasks\n"
         "    5.  Haiku 5.5              Fastest for quick answers\n    \u25b8   More models\n\n  \u25cf High effort \u2190/\u2192 to adjust\n\n"
         "  Use /fast to turn on fast mode (Opus 5.5).\n\n  s to use this session only \u00b7 Enter to save \u00b7 Esc to cancel\n")


class ModelPicker(unittest.TestCase):
    def test_model_picker_is_a_question(self):
        m = server.parse_menu(MODEL)
        self.assertEqual(m["question"], "Select model Your pick is the default for new sessions. For other models, use --model.")
        self.assertEqual([o["label"].split()[0] for o in m["options"]], ["Default", "Opus", "Fable", "Sonnet", "Haiku", "More"])
        self.assertEqual(m["selected"], 1)

    # Claude Code 2.1.339's /effort, under a chat: its key hint ends "Esc to cancel" but it has no \u276f list, so the chat's own prompt isn't one
    EFFORT = ("\u276f Do a security audit of my Mac mini which I use as my\n  AI development server.\n\n  You have bypass permissions.\n\n"
              "\u23fa I'll start with read-only recon.\n" + "\n" * 12 + "\u273d Flamb\u00e9ing\u2026 (1m 59s)\n" + "\u2594" * 60 + "\n  Effort\n\n"
              "                             Faster                             Smarter\n"
              "                             \u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u2500\u25b2" + "\u2500" * 31 + "      Ultracode  off\n"
              "                             low     medium     high     xhigh      max      Tab to toggle\n\n\n"
              "  \u2190/\u2192 to adjust \u00b7 s to use this session only \u00b7 Enter to save \u00b7 Esc to cancel\n")

    def test_effort_slider(self):
        m = server.parse_menu(self.EFFORT)
        self.assertEqual((m["question"], [o["label"] for o in m["options"]], m["selected"], m["mode"]),
                         ("Effort", ["low", "medium", "high", "xhigh", "max"], 1, "slider"))
        self.assertIsNone(server.parse_menu(self.EFFORT.replace("\u25b2", "\u2500")))  # no marker: nothing to pick, and still not the chat's prompt


# Claude Code 2.1.339's AskUserQuestion with two questions, on the second (a multi-select), after Enter on an empty "Type something else":
# the cursor sits on Next, which is indented past the numbered options, and the tab row starts "Ask" with the current tab reversed
ASK = ("\x1b[49m" + "─" * 60 + "\n  \x1b[1mAsk\x1b[0m  Restarts ✔  \x1b[1;7m Access \x1b[0m  Submit\n\n  Which access changes?\n"
       "    \x1b[38;5;246m1.\x1b[39m [ ] SSH keys only\n           \x1b[38;5;246mPassword off\x1b[39m\n"
       "    \x1b[38;5;246m2.\x1b[39m [ ] Screen Sharing admin only\n           \x1b[38;5;246mAdmin only\x1b[39m\n"
       "    \x1b[38;5;246m3.\x1b[39m [ ] SMB off\n           \x1b[38;5;246mNo shares\x1b[39m\n"
       "    \x1b[38;5;246m4. \x1b[39m[ ] \x1b[38;5;246mType something else\x1b[39m\n  \x1b[38;5;153m❯\x1b[39m    \x1b[1m\x1b[38;5;153mNext\x1b[0m\n\n"
       "  \x1b[38;5;246m↑/↓ to navigate · Enter to confirm · Esc to cancel\x1b[39m\n")


class AskQuestion(unittest.TestCase):
    def screen(self, scr):
        with mock.patch.object(server, "tm", lambda *a, **k: scr): return server.pane_screen("x")["menu"]

    def test_cursor_on_next(self):  # was no question at all, so a typed answer went out as a message and failed
        m = self.screen(ASK)
        self.assertEqual((m["question"], [o["label"] for o in m["options"]], m["selected"]),
                         ("Which access changes?", ["[ ] SSH keys only", "[ ] Screen Sharing admin only", "[ ] SMB off", "[ ] Type something else", "Next"], 4))
        self.assertEqual(m["options"][0]["desc"], "Password off")
        up = ASK.replace("  \x1b[38;5;153m❯\x1b[39m    \x1b[1m", "       \x1b[1m").replace("    \x1b[38;5;246m1.", "  ❯ \x1b[38;5;246m1.")
        self.assertEqual(self.screen(up)["selected"], 0)

    def test_tabs(self):
        self.assertEqual(self.screen(ASK)["tabs"], [{"label": "Restarts", "done": True, "current": False}, {"label": "Access", "done": False, "current": True}])
        old = ASK.replace("  \x1b[1mAsk\x1b[0m  Restarts ✔  \x1b[1;7m Access \x1b[0m  Submit",
                          "←  ☒ Restarts  \x1b[48;5;153m☐ Access\x1b[0m  ✔ Submit  →")  # up to 2.1.33x
        self.assertEqual(self.screen(old)["tabs"], [{"label": "Restarts", "done": True, "current": False}, {"label": "Access", "done": False, "current": True}])

    def test_trust_a_folder(self):  # a new folder's trust question, with the lower-case hints Claude Code now writes: was no question, so only the terminal could answer it
        m = server.parse_menu(TRUST)
        self.assertEqual(([o["label"] for o in m["options"]], m["selected"], m["mode"]), (["No, exit", "Yes, I trust this folder"], 0, "arrows"))
        self.assertIsNone(server.parse_menu(TRUST.replace("enter to confirm · esc to cancel", "esc to close")))  # a viewer still isn't one


TRUST = (" " + "─" * 60 + "\n Accessing workspace:\n\n /Users/example/projects/demo\n\n Quick safety check: Is this a project you created or one you trust?\n\n"
         " Files here can run code and change settings without asking.\n Security guide\n\n ❯ No, exit\n   Yes, I trust this folder\n\n"
         " enter to confirm · esc to cancel\n")


if __name__ == "__main__": unittest.main()
