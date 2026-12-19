"""Edit and resend: Claude Code puts a prompt stopped before any reply back in its input box, so the deck must clear it
(and only it) before typing, stop a running reply first, and show the stopped prompt as replaced, not as another message."""
import base64, http.client, json, re, sys, tempfile, threading, time, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import boot, serve
TMP = tempfile.mkdtemp()
server = boot(TMP, "deckedittest")

RULE = "\x1b[38;5;244m" + "─" * 110
TEA = "Write a 1500 word essay on the history of tea. Do not use any tools."

class Term:
    """Claude Code's screen as captured in tmux (2.1.348), driven by the keys the deck sends. ctrl+s stashes what is typed and, on an
    empty box, brings it back; sending a message brings it back too (2.1.353). stash=False is a Claude Code without it."""
    def __init__(self, box="", hint=None, working=False, restore=None, late=0, stash=True):
        self.box, self.hint, self.working, self.restore, self.sent, self.keys, self.buf, self.late = box, hint, working, restore, [], [], "", late
        self.due, self.can_stash, self.stashed = None, stash, None
    def screen(self):
        line = "\x1b[39m❯\xa0" + (f"\x1b[2m{self.hint}\x1b[0m" if self.hint and not self.box else self.box.replace("\n", "\n  "))
        busy = ["✶ Gusting… (1s · ↓ 31 tokens · thinking)"] if self.working else ["✻ Baked for 29s · done 7:57 AM"]
        note = [" " * 60 + "draft stashed"] if self.stashed else []  # shown above the box for as long as a draft is stashed (2.1.353)
        return "\n".join(["  a reply", *busy, *note, RULE, line, RULE, "  Cost: $0.05 | Day: $59.57", ""])
    def __call__(self, key, *a, ok=False, inp=None):
        if a[0] == "capture-pane":
            if self.due is not None:
                self.due -= 1
                if self.due <= 0: self.box, self.due = self.restore, None
            s = self.screen(); return s if "-e" in a else re.sub(r"\x1b\[[0-9;]*m", "", s)
        if a[0] == "load-buffer": self.buf = inp
        elif a[0] == "paste-buffer": self.box += self.buf
        elif a[0] == "send-keys":
            k = a[-1]; self.keys.append(k)
            if k == "Enter" and self.box: self.sent.append(self.box); self.box, self.stashed = self.stashed or "", None
            elif k == "C-c": self.box = ""
            elif k == "C-s" and self.can_stash:
                if self.box: self.stashed, self.box = self.box, ""
                elif self.stashed: self.box, self.stashed = self.stashed, None
            elif k == "Escape" and self.working:
                self.working = False
                if self.late: self.due = self.late
                else: self.box = self.restore or self.box
        return True if ok else ""

class Deliver(unittest.TestCase):
    def setUp(self): self.old = server.tm
    def tearDown(self): server.tm = self.old
    def run_deliver(self, term, text, known=()):
        server.tm = term; return server.deliver("t.1", text, (), lambda: [(k, 0) for k in known])

    def test_a_stopped_prompt_put_back_in_the_box_is_cleared_not_glued(self):
        t = Term(box=TEA)  # what the pane showed after Esc stopped the reply before any text
        self.assertIsNone(self.run_deliver(t, "Just say hi.", [TEA]))
        self.assertEqual(t.sent, ["Just say hi."])

    def test_a_long_paste_put_back_as_a_placeholder_is_cleared(self):
        t = Term(box="[Pasted text #2 +30 lines]")
        self.assertIsNone(self.run_deliver(t, "Shorter, please.", ["Think hard, then write a 2000 word essay on canals.\n" + "\n".join(f"Point {i}" for i in range(30))]))
        self.assertEqual(t.sent, ["Shorter, please."])

    def test_a_draft_typed_in_the_terminal_is_set_aside_and_comes_back(self):  # it used to block the chat's own send
        for working in (False, True):  # while Claude works, the message queues and the draft still comes back
            t = Term(box="half a thought typed on the Mac", working=working)
            self.assertIsNone(self.run_deliver(t, "Just say hi.", [TEA]))
            self.assertEqual((t.sent, t.box), (["Just say hi."], "half a thought typed on the Mac"))  # the draft back, and never sent
            self.assertNotIn("C-c", t.keys)

    def test_a_draft_already_stashed_is_never_sent(self):  # it comes back into the box as the message goes: a second Enter sent it
        t = Term(); t.stashed = "an older draft, stashed with ctrl+s"
        self.assertIsNone(self.run_deliver(t, "Just say hi."))
        self.assertEqual((t.sent, t.box, t.keys.count("Enter")), (["Just say hi."], "an older draft, stashed with ctrl+s", 1))

    def test_a_draft_typed_over_a_stashed_one_is_refused_and_both_are_kept(self):  # the stash holds one: stashing would lose the older
        t = Term(box="half a thought"); t.stashed = "an older draft"
        self.assertIn("stashed", self.run_deliver(t, "Just say hi."))
        self.assertEqual((t.sent, t.box, t.stashed), ([], "half a thought", "an older draft")); self.assertNotIn("C-s", t.keys)

    def test_without_a_stash_a_terminal_draft_is_kept_and_nothing_is_sent(self):
        t = Term(box="half a thought typed on the Mac", stash=False)
        self.assertIn("message box", self.run_deliver(t, "Just say hi.", [TEA]))
        self.assertEqual((t.sent, t.box), ([], "half a thought typed on the Mac")); self.assertNotIn("C-c", t.keys)

    def test_a_draft_comes_back_when_the_message_cant_be_typed(self):
        t = Term(box="half a thought"); orig = server.type_in; server.type_in = lambda pane, text, bracket=True: False
        try: self.assertIn("didn't take", self.run_deliver(t, "Just say hi."))
        finally: server.type_in = orig
        self.assertEqual((t.sent, t.box), ([], "half a thought"))

    def test_a_dim_hint_counts_as_empty(self):
        t = Term(hint="Press up to edit queued messages")
        self.assertIsNone(self.run_deliver(t, "Just say hi.", [TEA]))
        self.assertEqual(t.sent, ["Just say hi."]); self.assertNotIn("C-c", t.keys)

    def test_the_owners_own_paste_survives_a_deck_send(self):
        for box in ("[Pasted text #3 +12 lines]", "[Image #1]", "[Image #1] look at this"):
            t = Term(box=box)
            self.assertIsNone(self.run_deliver(t, "Just say hi.", [TEA, "look at this"]))
            self.assertEqual((t.sent, t.box), (["Just say hi."], box)); self.assertNotIn("C-c", t.keys)

    def test_a_placeholder_matches_only_a_prompt_of_its_shape(self):
        canals = "Think hard, then write a 2000 word essay on canals.\n" + "\n".join(f"Point {i}" for i in range(30))
        self.assertTrue(server.same_prompt("[Pasted text #2 +30 lines]", canals))
        self.assertTrue(server.same_prompt("Before [Pasted text #2 +30 lines] after", "Before\n\n" + canals + "\n\nafter"))
        self.assertFalse(server.same_prompt("[Pasted text #3 +12 lines]", canals))
        self.assertFalse(server.same_prompt("[Pasted text #3 +12 lines]", TEA))
        self.assertFalse(server.same_prompt("[Image #1]", TEA)); self.assertFalse(server.same_prompt("[Image #1] look", "look"))
        self.assertTrue(server.same_prompt("[Image #1] look", "look", 1))

    def test_text_isnt_cleared_while_claude_works(self):  # Ctrl-C would stop the reply
        t = Term(box=TEA, working=True)
        self.assertIn("working", self.run_deliver(t, "Just say hi.", [TEA]))
        self.assertEqual((t.sent, t.box), ([], TEA)); self.assertNotIn("C-c", t.keys)

    def test_a_late_restored_prompt_is_waited_for(self):
        t = Term(working=True, restore=TEA, late=4); server.tm = t
        self.assertIsNone(server.stop_reply("t.1", expect=True)); self.assertEqual(t.box, TEA)
        self.assertIsNone(server.deliver("t.1", "Just say hi.", (), lambda: [(TEA, 0)])); self.assertEqual(t.sent, ["Just say hi."])

    def test_prompt_match_ignores_wrapping(self):
        self.assertTrue(server.same_prompt("Write a 1500 word essay on the history\n  of tea. Do not use any tools.", TEA))
        self.assertFalse(server.same_prompt("Write a 1500 word essay", TEA))

    def test_stop_waits_for_the_reply_to_end(self):
        t = Term(working=True, restore=TEA); server.tm = t
        self.assertIsNone(server.stop_reply("t.1"))
        self.assertEqual(t.keys, ["Escape"]); self.assertFalse(t.working)
        self.assertIsNone(server.deliver("t.1", "Just say hi.", (), lambda: [(TEA, 0)])); self.assertEqual(t.sent, ["Just say hi."])

    def test_stop_that_doesnt_take_says_so(self):
        t, wait = Term(working=True), server.STOP_WAIT
        server.tm = lambda k, *a, **kw: t.keys.append(a[-1]) if a[0] == "send-keys" else t(k, *a, **kw)  # Esc goes unheard
        try: server.STOP_WAIT = 0.3; self.assertIn("stop", server.stop_reply("t.1").lower())
        finally: server.STOP_WAIT = wait

    def test_a_retried_enter_never_answers_a_question_that_came_up(self):  # as Codex's: the box is re-read before another Enter
        class Asks(Term):
            reads = None
            def screen(self):
                if self.reads is not None:
                    self.reads -= 1
                    if self.reads < 0: return "  Do you want to proceed?\n❯ 1. Yes\n  2. No\n\nEnter to confirm · Esc to cancel"
                return super().screen()
            def __call__(self, key, *a, ok=False, inp=None):
                if a[0] == "send-keys" and a[-1] == "Enter": self.keys.append("Enter"); self.reads = 1; return True if ok else ""  # taken late: a question follows
                return super().__call__(key, *a, ok=ok, inp=inp)
        t, sl = Asks(), server.time.sleep; server.time.sleep = lambda s: None
        try: self.assertIsNone(self.run_deliver(t, "Just say hi."))
        finally: server.time.sleep = sl
        self.assertEqual(t.keys.count("Enter"), 1)

    def test_a_message_not_taken_is_cleared_with_ctrl_c_noted(self):  # the page's own Ctrl-C right after would exit Claude
        class Deaf(Term):
            def __call__(self, key, *a, ok=False, inp=None):
                if a[0] == "send-keys" and a[-1] == "Enter": self.keys.append("Enter"); return True if ok else ""
                return super().__call__(key, *a, ok=ok, inp=inp)
        t, sl = Deaf(), server.time.sleep; server.time.sleep = lambda s: None; server.CTRL_C.pop("t.1", None)
        try: self.assertIn("didn't take", self.run_deliver(t, "Just say hi."))
        finally: server.time.sleep = sl
        self.assertEqual((t.box, t.keys[-1]), ("", "C-c")); self.assertLess(time.time() - server.CTRL_C["t.1"], 5)

    def test_rename_types_only_into_an_empty_box(self):  # a local chat's /rename: a draft would be sent with it, a question answered by its Enter
        names = ("valid_pane", "remote_chats", "chats", "find_file", "TOK")
        old, f = {k: getattr(server, k) for k in names}, Path(TMP, "rename.jsonl"); f.write_text("")
        server.valid_pane, server.remote_chats, server.chats, server.TOK = lambda p: True, lambda: [], lambda: [{"pane": "t.1"}], "rename-test"
        server.find_file = lambda sid: f
        srv = serve()
        
        def post(**b):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=15)
            c.request("POST", "/api/rename", json.dumps({"pane": "t.1", "session": "0" * 36, "name": "Tea", "claude": True, **b}),
                      {"X-Deck-Token": server.TOK, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
            r = c.getresponse(); return r.status, json.loads(r.read())
        try:
            server.tm = t = Term(box="half a thought"); code, d = post()
            self.assertEqual((code, t.sent, t.box), (409, [], "half a thought")); self.assertIn("message box", d["error"])
            server.tm = t = Term(); self.assertEqual(post(), (200, {"done": ["claude"]})); self.assertEqual(t.sent, ["/rename Tea"])
            calls = []; server.tm = lambda key, *a, **k: calls.append(a) or ""  # tmux read a name starting with "-" as a flag, and failed
            self.assertEqual(post(name="-x Tea;", claude=False, tmux=True), (200, {"done": ["tmux"]})); self.assertIn(("rename-window", "-t", "{P}", "--", "-x Tea\\;"), calls)
        finally: srv.shutdown(); srv.server_close(); [setattr(server, k, v) for k, v in old.items()]

def jl(**o): return json.dumps({"timestamp": "2026-12-16T07:56:00Z", "sessionId": "s", **o})
def prompt(u, p, text): return jl(type="user", uuid=u, parentUuid=p, promptId="x" + u, message={"role": "user", "content": text})
def reply(u, p, text): return jl(type="assistant", uuid=u, parentUuid=p, message={"role": "assistant", "content": [{"type": "text", "text": text}]})

class Transcript(unittest.TestCase):
    def items(self, lines):
        f = Path(TMP, f"{self.id()}.jsonl"); f.write_text("\n".join(lines) + "\n")
        return [(x["role"], x["text"]) for x in server.messages(f) if x.get("text")]

    def test_a_prompt_claude_code_took_back_is_replaced_by_the_next(self):
        # Esc before any reply: Claude Code drops the prompt, and the next one hangs off the same parent
        self.assertEqual(self.items([prompt("a", "r", TEA), jl(type="attachment", uuid="b", parentUuid="a", attachment={"type": "date"}), prompt("c", "r", "Just say hi."), reply("d", "c", "Hi.")]),
                         [("user", "Just say hi."), ("assistant", "Hi.")])

    def test_ordinary_turns_are_kept(self):
        self.assertEqual(self.items([prompt("a", "r", TEA), reply("b", "a", "Tea."), prompt("c", "b", "Thanks")]),
                         [("user", TEA), ("assistant", "Tea."), ("user", "Thanks")])

    def stopped(self, lines):
        f = Path(TMP, f"{self.id()}.jsonl"); f.write_text("\n".join(lines) + "\n"); old = server.chat_file
        server.chat_file = lambda sid, host=None: f
        try: return server.stopped_prompt("s")
        finally: server.chat_file = old

    def test_only_an_unanswered_last_prompt_is_offered(self):
        self.assertEqual(self.stopped([reply("z", "r", "Hello."), prompt("a", "z", TEA)]), [(TEA, 0)])
        self.assertEqual(self.stopped([prompt("a", "r", TEA), reply("b", "a", "Tea.")]), [])
        self.assertEqual(self.stopped([prompt("a", "r", TEA), reply("b", "a", "Tea, the"), prompt("c", "b", "[Request interrupted by user]")]), [])
        img = jl(type="user", uuid="a", parentUuid="r", promptId="xa", message={"role": "user", "content": [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ""}}, {"type": "text", "text": "[Image #1] look"}]})
        self.assertEqual(self.stopped([reply("z", "r", "Hello."), img]), [("look", 1)])

    def test_the_internal_tag_never_reaches_the_page(self):
        f = Path(TMP, "tag.jsonl"); f.write_text(prompt("a", "r", TEA) + "\n")
        self.assertFalse([k for x in server.messages(f) for k in x if k.startswith("_")])

    def test_a_line_separator_in_a_message_keeps_the_line_count(self):  # str.splitlines() broke U+2028 lines in two: items lost, images 404
        img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw=="}}
        f = Path(TMP, "sep.jsonl"); lines = [prompt("a", "r", "one\u2028two"), reply("b", "a", "Para\u2029graph \u0085 done."),
                                               jl(type="user", uuid="c", parentUuid="b", promptId="xc", message={"role": "user", "content": [img, {"type": "text", "text": "look"}]})]
        f.write_text("\n".join(lines).replace("\\u2028", "\u2028").replace("\\u2029", "\u2029").replace("\\u0085", "\u0085") + "\n")
        self.assertIn("\u2028", f.read_text())
        items = server.messages(f)
        self.assertEqual([x.get("text") for x in items if x["kind"] == "text"], ["one\u2028two", "Para\u2029graph \u0085 done.", "look"])
        n, bi, ii = map(int, next(x for x in items if x["kind"] == "image")["img"][0].split("/"))
        self.assertEqual(server.image(f, n, bi, ii), ("image/png", base64.b64decode("iVBORw==")))

    def test_one_rule_for_a_prompt(self):  # a chat that began with a paste was counted as a prompt but never given it as its title
        f = Path(TMP, "paste.jsonl"); f.write_text("\n".join(json.dumps(json.loads(x), separators=(",", ":")) for x in [prompt("a", None, "<command-name>/clear</command-name>"), prompt("b", "a", "<pasted_content>the log</pasted_content>"),
                                                            reply("c", "b", "Seen."), prompt("d", "c", "thanks")]) + "\n")  # compact, as Claude Code writes it
        self.assertEqual(server.first_prompt(f), "the log"); self.assertEqual((server.info(f)["prompts"], server.info(f)["replies"]), (2, 1))

    def test_side_chat_reads_are_dropped_when_idle(self):  # btw_chats kept a reader per transcript for ever
        f = Path(TMP, "btw.jsonl"); f.write_text(jl(type="user", message={"content": "hi"}) + "\n")
        self.assertEqual(server.btw_chats(f), []); k = (str(f), "btw"); self.assertIn(k, server._msgs)
        server._msgs[k]["used"] -= 601; server.messages(f); self.assertNotIn(k, server._msgs)

class Sent(unittest.TestCase):
    def test_a_short_queued_text_isnt_taken_for_the_end_of_another(self):
        server.SENT["g"] = [("ok", time.time() - 2)]
        items = [{"role": "user", "kind": "text", "text": "that's ok", "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}]
        self.assertEqual([x["text"] for x in server.with_sent("g", items) if x.get("queued")], ["ok"])

class Merge(unittest.TestCase):
    def test_merge_clears_a_stopped_prompt_too(self):
        got, old = [], {k: getattr(server, k) for k in ("wt_chat", "merge_state", "deliver", "stopped_prompt")}
        server.wt_chat = lambda p: ({"pane": p, "session": "s"}, {"base": "main"})
        server.merge_state = lambda w: {"state": "needs-chat", "why": "behind"}
        server.stopped_prompt = lambda sid, host=None: [(TEA, 0)] if sid == "s" else []
        server.deliver = lambda pane, text, imgs=(), known=lambda: (): got.append(known())
        try: self.assertTrue(server.merge("t.1")["asked"])
        finally: [setattr(server, k, v) for k, v in old.items()]; server.MERGES.clear()
        self.assertEqual(got, [[(TEA, 0)]])

class Retry(unittest.TestCase):
    def test_a_retried_send_is_sent_once(self):  # the page retries after a dropped connection with the same id
        names = ("valid_pane", "remote_chats", "chats", "pane_screen", "view_agent", "deliver", "stop_reply", "TOK")
        old, sent = {k: getattr(server, k) for k in names}, []
        server.valid_pane, server.remote_chats, server.chats = lambda p: True, lambda: [], lambda: [{"pane": "t.1"}]
        server.pane_screen, server.view_agent, server.TOK = lambda p: {"menu": None, "login": None, "working": True}, lambda p, ag=None: None, "edit-test"
        server.stop_reply = lambda p, expect=False: time.sleep(0.4)
        server.deliver = lambda pane, text, imgs=(), known=lambda: (): sent.append(text)
        srv = serve()
        out = []
        def post():
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=15)
            c.request("POST", "/api/send", json.dumps({"pane": "t.1", "text": "Just say hi.", "edit": 1, "id": "retry1"}),
                      {"X-Deck-Token": server.TOK, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
            r = c.getresponse(); out.append((r.status, json.loads(r.read())))
        try:
            ts = [threading.Thread(target=post) for _ in range(2)]; [x.start() for x in ts]; [x.join() for x in ts]
        finally: srv.shutdown(); srv.server_close(); [setattr(server, k, v) for k, v in old.items()]
        self.assertEqual(sent, ["Just say hi."]); self.assertEqual([s for s, _ in out], [200, 200])

class LongPaste(unittest.TestCase):
    def test_message_over_tmux_command_limit(self):
        """tmux refuses a command over 16 KB, so a long message must reach the pane through stdin, in full."""
        import shutil, subprocess
        if not shutil.which("tmux"): self.skipTest("no tmux")
        out, sock = Path(TMP, "pasted.txt"), "decklongtest"
        subprocess.run(["tmux", "-L", sock, "new-session", "-d", "-x", "200", "-y", "50", f"stty raw -echo; cat > {out}"], check=True)
        self.addCleanup(subprocess.run, ["tmux", "-L", sock, "kill-server"], capture_output=True)
        pane = sock + "." + subprocess.run(["tmux", "-L", sock, "display", "-p", "#{pane_id}"], capture_output=True, text=True).stdout.strip()[1:]
        time.sleep(0.5)  # raw mode, as Claude Code runs: a cooked tty holds a line until Enter and caps it at 1 KB
        text = "".join(f"word{i} " for i in range(5000))  # ~39,000 characters
        self.assertTrue(server.type_in(pane, text))
        end = time.time() + 5
        while time.time() < end and (not out.exists() or out.stat().st_size < len(text)): time.sleep(0.1)
        self.assertEqual(out.read_text(), text)

    def test_two_chats_typing_at_once_never_swap(self):  # tmux buffers are per server: one shared name let a message land in the other chat
        import shutil, subprocess
        if not shutil.which("tmux"): self.skipTest("no tmux")
        sock, outs = "deckswaptest", [Path(TMP, f"swap{i}.txt") for i in (0, 1)]
        subprocess.run(["tmux", "-L", sock, "new-session", "-d", f"stty raw -echo; cat > {outs[0]}", ";", "new-window", f"stty raw -echo; cat > {outs[1]}"], check=True)
        self.addCleanup(subprocess.run, ["tmux", "-L", sock, "kill-server"], capture_output=True)
        panes = [sock + "." + x[1:] for x in subprocess.run(["tmux", "-L", sock, "list-panes", "-a", "-F", "#{pane_id}"], capture_output=True, text=True).stdout.split()]
        time.sleep(0.5)
        def go(i): [server.type_in(panes[i], f"{'AB'[i]}{n};") for n in range(60)]
        ts = [threading.Thread(target=go, args=(i,)) for i in (0, 1)]; [x.start() for x in ts]; [x.join() for x in ts]
        end = time.time() + 5
        while time.time() < end and any(not o.exists() or o.read_text().count(";") < 60 for o in outs): time.sleep(0.1)
        self.assertEqual([o.read_text() for o in outs], ["".join(f"{c}{n};" for n in range(60)) for c in "AB"])
        self.assertEqual(subprocess.run(["tmux", "-L", sock, "list-buffers"], capture_output=True, text=True).stdout, "")

if __name__ == "__main__": unittest.main()
