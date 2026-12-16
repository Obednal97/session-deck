"""Edit and resend: Claude Code puts a prompt stopped before any reply back in its input box, so the deck must clear it
(and only it) before typing, stop a running reply first, and show the stopped prompt as replaced, not as another message."""
import json, os, re, sys, tempfile, time, unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckedittest", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude", DECK_FOLDERS=TMP)
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's

RULE = "\x1b[38;5;244m" + "─" * 110
TEA = "Write a 1500 word essay on the history of tea. Do not use any tools."

class Term:
    """Claude Code's screen as captured in tmux (2.1.348), driven by the keys the deck sends."""
    def __init__(self, box="", hint=None, working=False, restore=None):
        self.box, self.hint, self.working, self.restore, self.sent, self.keys, self.buf = box, hint, working, restore, [], [], ""
    def screen(self):
        line = "\x1b[39m❯\xa0" + (f"\x1b[2m{self.hint}\x1b[0m" if self.hint and not self.box else self.box.replace("\n", "\n  "))
        busy = ["✶ Gusting… (1s · ↓ 31 tokens · thinking)"] if self.working else ["✻ Baked for 29s · done 7:57 AM"]
        return "\n".join(["  a reply", *busy, RULE, line, RULE, "  Cost: $0.05 | Day: $59.57", ""])
    def __call__(self, key, *a, ok=False):
        if a[0] == "capture-pane":
            s = self.screen(); return s if "-e" in a else re.sub(r"\x1b\[[0-9;]*m", "", s)
        if a[0] == "set-buffer": self.buf = a[-1]
        elif a[0] == "paste-buffer": self.box += self.buf
        elif a[0] == "send-keys":
            k = a[-1]; self.keys.append(k)
            if k == "Enter" and self.box: self.sent.append(self.box); self.box = ""
            elif k == "C-c": self.box = ""
            elif k == "Escape" and self.working: self.working = False; self.box = self.restore or self.box
        return True if ok else ""

class Deliver(unittest.TestCase):
    def setUp(self): self.old = server.tm
    def tearDown(self): server.tm = self.old
    def run_deliver(self, term, text, known=()):
        server.tm = term; return server.deliver("t.1", text, (), lambda: known)

    def test_a_stopped_prompt_put_back_in_the_box_is_cleared_not_glued(self):
        t = Term(box=TEA)  # what the pane showed after Esc stopped the reply before any text
        self.assertIsNone(self.run_deliver(t, "Just say hi.", [TEA]))
        self.assertEqual(t.sent, ["Just say hi."])

    def test_a_long_paste_put_back_as_a_placeholder_is_cleared(self):
        t = Term(box="[Pasted text #2 +30 lines]")
        self.assertIsNone(self.run_deliver(t, "Shorter, please.", ["Think hard, then write a 2000 word essay on canals.\n" + "\n".join(f"Point {i}" for i in range(30))]))
        self.assertEqual(t.sent, ["Shorter, please."])

    def test_text_typed_in_the_terminal_is_kept_and_nothing_is_sent(self):
        t = Term(box="half a thought typed on the Mac")
        err = self.run_deliver(t, "Just say hi.", [TEA])
        self.assertIn("message box", err); self.assertEqual(t.sent, []); self.assertEqual(t.box, "half a thought typed on the Mac")
        self.assertNotIn("C-c", t.keys)

    def test_a_dim_hint_counts_as_empty(self):
        t = Term(hint="Press up to edit queued messages")
        self.assertIsNone(self.run_deliver(t, "Just say hi.", [TEA]))
        self.assertEqual(t.sent, ["Just say hi."]); self.assertNotIn("C-c", t.keys)

    def test_prompt_match_ignores_wrapping(self):
        self.assertTrue(server.same_prompt("Write a 1500 word essay on the history\n  of tea. Do not use any tools.", TEA))
        self.assertFalse(server.same_prompt("Write a 1500 word essay", TEA))

    def test_stop_waits_for_the_reply_to_end(self):
        t = Term(working=True, restore=TEA); server.tm = t
        self.assertIsNone(server.stop_reply("t.1"))
        self.assertEqual(t.keys, ["Escape"]); self.assertFalse(t.working)
        self.assertIsNone(server.deliver("t.1", "Just say hi.", (), lambda: [TEA])); self.assertEqual(t.sent, ["Just say hi."])

    def test_stop_that_doesnt_take_says_so(self):
        t, wait = Term(working=True), server.STOP_WAIT
        server.tm = lambda k, *a, ok=False: t.keys.append(a[-1]) if a[0] == "send-keys" else t(k, *a, ok=ok)  # Esc goes unheard
        try: server.STOP_WAIT = 0.3; self.assertIn("stop", server.stop_reply("t.1").lower())
        finally: server.STOP_WAIT = wait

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

    def test_the_internal_tag_never_reaches_the_page(self):
        f = Path(TMP, "tag.jsonl"); f.write_text(prompt("a", "r", TEA) + "\n")
        self.assertFalse([k for x in server.messages(f) for k in x if k.startswith("_")])

class Sent(unittest.TestCase):
    def test_text_glued_onto_a_stopped_prompt_is_not_left_queued(self):
        server.SENT["g"] = [("Just say hi.", time.time() - 2)]
        items = [{"role": "user", "kind": "text", "text": TEA + "Just say hi.", "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}]
        self.assertFalse([x for x in server.with_sent("g", items) if x.get("queued")])

if __name__ == "__main__": unittest.main()
