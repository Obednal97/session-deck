"""A /btw side question opens a panel beside the chat that keeps the keyboard until Esc or ctrl+x tab. Text the deck typed
while it was open went into the panel as another side question: never saved to the transcript, so the deck showed the
message as queued for good while Claude answered it in the panel. The deck now hands the keyboard back to the main prompt
first (ctrl+x tab), leaving the panel and its answers open."""
import json, os, re, subprocess, sys, tempfile, time, unicodedata, unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import boot, until
TMP = tempfile.mkdtemp()
server = boot(TMP, "decksidetest")
from test_edit_resend import Term

W = 88  # the chat's column; the panel is drawn to its right after a │ (Claude Code 2.1.352)
FOCUSED = "  esc to go back · ctrl+x c/f/s to copy/fork/send · ctrl+x x to close"
ANSWERING = "  esc to stop · ctrl+x c/f/s to copy/fork/send · ctrl+x x to close"
AWAY = "  ctrl+x tab to type here · /btw to hide"
CUT = "  esc to stop · ctrl+x c/f/s to copy/fork/send"  # a follow-up being answered in a narrow panel (2.1.353): "· ctrl+x x to close" doesn't fit

def chorded(t, a):
    """ctrl+x and its key as the deck sends them, one after the other, joined back into one chord."""
    if a[0] != "send-keys": return a
    if a[-1] == "C-x" and len(a) == 4: t.cx = True; return None
    if getattr(t, "cx", False): t.cx = False; return a[:3] + ("C-x",) + a[3:]
    return a

class SideTerm(Term):
    """Term with a side question panel open: typing and Enter go to the panel while it has the keyboard."""
    def __init__(self, focused=True, keys=FOCUSED, chat=("  a reply",), stuck=False, **kw):
        super().__init__(**kw); self.focused, self.footer, self.chat, self.stuck, self.side, self.sbox = focused, keys, chat, stuck, [], ""
    def screen(self):
        main = super().screen().split("\n"); k = next(i for i, l in enumerate(main) if "─" * 50 in l)
        panel = [" ❯ what is 2+2? one word", "", " ⏺ Four.", "", "─" * 70, " ❯ " + (self.sbox or "Ask a side question ⏎"), "─" * 70,
                 self.footer if self.focused else AWAY]
        left = list(self.chat) + main[:k]; left = [""] * (len(panel) - len(left)) + left
        return "\n".join([l.ljust(W) + "│" + p for l, p in zip(left, panel)] + main[k:])
    def __call__(self, key, *a, ok=False, inp=None):
        a = chorded(self, a)
        if a is None: return True if ok else ""
        if a[0] == "send-keys" and a[-2:] == ("C-x", "Tab"):
            self.keys.append("C-x Tab"); self.focused = self.focused if self.stuck else not self.focused; return True if ok else ""
        if self.focused and a[0] == "paste-buffer": self.sbox += self.buf; return True if ok else ""
        if self.focused and a[0] == "send-keys" and a[-1] == "Escape":
            self.keys.append("Escape"); self.focused = self.focused and self.stuck; return True if ok else ""
        if self.focused and a[0] == "send-keys" and a[-1] == "Enter":
            self.keys.append("Enter")
            if self.sbox: self.side.append(self.sbox); self.sbox = ""
            return True if ok else ""
        return super().__call__(key, *a, ok=ok, inp=inp)

class SidePanel(unittest.TestCase):
    def setUp(self): self.old = server.tm
    def tearDown(self): server.tm = self.old
    def send(self, t, text="where is the onboarding flow built?"):
        server.tm = t; return server.deliver("t.1", text, (), lambda: [])

    def test_a_message_goes_to_the_chat_not_the_side_panel(self):
        t = SideTerm(hint="how's wave 4 going")  # the screen in the report: a suggestion in the chat's box, the panel focused
        self.assertIsNone(self.send(t))
        self.assertEqual((t.sent, t.side), (["where is the onboarding flow built?"], []))
        self.assertFalse(t.focused)  # the panel stays open, without the keyboard

    def test_a_panel_still_answering_gives_the_keyboard_back_too(self):
        t = SideTerm(keys=ANSWERING)
        self.assertIsNone(self.send(t)); self.assertEqual((t.sent, t.side), (["where is the onboarding flow built?"], []))

    def test_a_panel_without_the_keyboard_is_left_alone(self):
        t = SideTerm(focused=False)
        self.assertIsNone(self.send(t)); self.assertNotIn("C-x Tab", t.keys); self.assertEqual(t.sent, ["where is the onboarding flow built?"])

    def test_the_panels_keys_quoted_in_a_reply_dont_count(self):  # a chat about this bug shows the footer text as plain lines
        t = Term(); old = t.screen
        t.screen = lambda: "  The footer reads:\n" + FOCUSED + "\n" + "─" * 70 + "\n" + FOCUSED + "\n" + old()
        self.assertIsNone(self.send(t)); self.assertNotIn("C-x Tab", t.keys)

    def test_a_panel_that_keeps_the_keyboard_sends_nothing(self):
        t = SideTerm(stuck=True)
        self.assertIn("side question", self.send(t)); self.assertEqual((t.sent, t.side), ([], []))

    def test_end_chat_types_exit_into_the_chat(self):  # with the panel holding the keyboard, /exit became a side question
        t = SideTerm(); server.tm = t; old = server.live_sessions; server.live_sessions = lambda: []
        try: server.end_chat("t.1")
        finally: server.live_sessions = old
        self.assertEqual((t.sent, t.side), (["/exit"], [])); self.assertFalse(t.focused)

    def test_keys_from_the_deck_reach_the_chat(self):  # Send now, Esc, menu keys: meant for the chat, not the panel
        t = SideTerm(); server.tm = t
        server.focus_chat("t.1"); self.assertFalse(t.focused)


SEL = "\x1b[1;7m"

class BtwTerm(Term):
    """Claude Code with /btw (2.1.352): "/btw <q>" from the chat's prompt opens a new tab, selected and focused; typing while
    the panel is focused is a follow-up in the selected tab; from the chat, ctrl+x tab focuses the shown tab, then steps through
    the others (wrapping) and back to the chat; Esc goes back to the chat; ctrl+x x closes the selected tab; a bare "/btw" hides
    or shows the panel."""
    def __init__(self, tabs=(), sel=None, focused=False, hidden=False, **kw):
        super().__init__(**kw); self.tabs = [[q] for q in tabs]; self.sel = len(self.tabs) - 1 if sel is None else sel
        self.focused, self.hidden, self.sbox, self.entry, self.forks = focused, hidden, "", self.sel, []
    def screen(self):
        main = super().screen().split("\n"); k = next(i for i, l in enumerate(main) if "─" * 50 in l)
        if not self.tabs or self.hidden: return "\n".join(main)
        head = "" if len(self.tabs) == 1 else "   ".join((SEL + t[0] + "\x1b[0m") if i == self.sel and self.focused else t[0] for i, t in enumerate(self.tabs))
        body = [x for q in self.tabs[self.sel] for x in (" ❯ " + q, "", " ⏺ An answer.", "")]
        panel = [" " + head.ljust(60) + "  ✕", ""] + body + ["─" * 70, " ❯ " + (self.sbox or "Ask a side question" + (" ⏎" if self.focused else "")), "─" * 70,
                 (getattr(self, "answer_keys", ANSWERING) if getattr(self, "answering", False) else FOCUSED) if self.focused else AWAY]
        left = main[:k]; left = [""] * (len(panel) - len(left)) + left
        return "\n".join([l.ljust(W) + "\x1b[48;5;235m│\x1b[39m" + p for l, p in zip(left, panel)] + main[k:])
    def __call__(self, key, *a, ok=False, inp=None):
        r = True if ok else ""
        a = chorded(self, a)
        if a is None: return r
        if a[0] == "send-keys" and a[-2:] in (("C-x", "s"), ("C-x", "f")) and self.focused:
            q = self.tabs[self.sel][-1]
            if a[-1] == "f": self.forks.append(self.sel)
            elif not self.box: self.box = f"From a side chat. The question:\n> {q}\n\nClaude's answer:\n> An answer."
            return r
        if a[0] == "send-keys" and a[-2:] == ("C-x", "Tab"):
            self.keys.append("C-x Tab")
            if not self.tabs or self.hidden: return r
            if not self.focused: self.focused, self.entry = True, self.sel
            else:
                n = (self.sel + 1) % len(self.tabs)
                if n == self.entry: self.focused = False
                else: self.sel = n
            return r
        if a[0] == "send-keys" and a[-1] == "Escape" and self.focused: self.keys.append("Escape"); self.focused = False; return r
        if a[0] == "send-keys" and a[-2:] == ("C-x", "x"):
            self.keys.append("C-x x")
            if self.focused: del self.tabs[self.sel]; self.sel = len(self.tabs) - 1; self.focused = False
            return r
        if self.focused and a[0] == "paste-buffer": self.sbox += self.buf; return r
        if a[0] == "send-keys" and a[-1] == "Enter":
            if self.focused:
                self.keys.append("Enter")
                if self.sbox: self.tabs[self.sel].append(self.sbox); self.sbox = ""; self.answering = not getattr(self, "quick", False)
                return r
            if self.box.startswith("/btw"):
                self.keys.append("Enter"); q = self.box[4:].strip(); self.box = ""
                if q: self.tabs.append([q]); self.sel, self.entry, self.focused, self.hidden, self.answering = len(self.tabs) - 1, len(self.tabs) - 1, True, False, True
                elif self.tabs: self.hidden = not self.hidden
                return r
        return super().__call__(key, *a, ok=ok, inp=inp)

bare = lambda p: p and {k: v for k, v in p.items() if k != "body"}

class LateTerm(BtwTerm):
    """BtwTerm redrawn late, as a busy Claude Code is: after each key the screen shows what it showed before for `lag` more reads."""
    def __init__(self, lag=15, **kw): super().__init__(**kw); self.lag, self.stale, self.left = lag, None, 0
    def __call__(self, key, *a, ok=False, inp=None):
        if a[0] == "capture-pane" and self.left > 0:
            self.left -= 1; return self.stale if "-e" in a else re.sub(r"\x1b\[[0-9;]*m", "", self.stale)
        if a[0] in ("send-keys", "paste-buffer"):
            if self.left <= 0: self.stale = self.screen()
            self.left = self.lag
        return super().__call__(key, *a, ok=ok, inp=inp)

class Btw(unittest.TestCase):
    def setUp(self): self.old = server.tm
    def tearDown(self): server.tm = self.old
    def use(self, t): server.tm = t; return t

    def test_the_panel_is_read_off_the_screen(self):
        self.use(BtwTerm(tabs=["rivers", "lakes"], focused=True))
        self.assertEqual(bare(server.side_panel("t.1")), {"focused": True, "answering": False, "tabs": ["rivers", "lakes"], "sel": 1, "box": ""})
        self.use(BtwTerm(tabs=["rivers"])); self.assertEqual(bare(server.side_panel("t.1")), {"focused": False, "answering": False, "tabs": [], "sel": None, "box": ""})
        self.use(BtwTerm()); self.assertIsNone(server.side_panel("t.1"))

    def test_the_newest_answer_is_read_off_the_panel(self):  # Claude Code saves it to the transcript only when the chat's turn ends
        body = [" ❯ an older question", "", " ⏺ An older answer.", "", " ❯ In build 522, how can I create an all-day", "   event spanning multiple days?", "",
                " ● Bash(grep -rn isAllDay | head -30)", " ✘ Bash(sed -n 60,82p …) · failed", "", " ● No, not directly in 522. A new all-day",
                "   event can't be stretched.", "", "   1. When you turn on All day, the editor", "      shows a single date.", "   2. A route that should work:",
                "      - Drag on empty time, or type the", "        times.", " ↑ 207 more · ↓ 21 more"]
        self.assertEqual(server.side_last(body), {"q": "In build 522, how can I create an all-day event spanning multiple days?", "more": True,
            "a": "No, not directly in 522. A new all-day event can't be stretched.\n\n1. When you turn on All day, the editor shows a single date.\n"
                 "2. A route that should work:\n   - Drag on empty time, or type the times."})
        self.assertEqual(server.side_last([" ❯ still thinking about it", "", " ● Read(Sources/AppUI/EventEditor.swift)"]), {"q": "still thinking about it", "a": "", "more": False})
        self.assertIsNone(server.side_last(["", "  nothing asked yet"]))

    def test_an_answer_whose_question_has_scrolled_off_is_still_read(self):  # a long answer: the panel shows only its end
        body = ["     and event types (Focus time, Out of", "     office).", "   - Then:", "     a. The full check on final main.", "",
                "   Your decisions still open", "   - Whether plain http:// images should", "     load.", "", " ↑ 86 more"]
        self.assertEqual(server.side_last(body), {"q": "", "cut": True, "more": False,
            "a": "and event types (Focus time, Out of office).\n- Then:\n  a. The full check on final main.\n\nYour decisions still open\n"
                 "- Whether plain http:// images should load."})

    def test_the_scrollbar_drawn_under_the_mouse_is_not_read_as_text(self):  # as captured from 2.1.353 with the mouse over the panel
        g, bar = "\x1b[38;5;153m\x1b[48;5;235m│\x1b[39m", "\x1b[38;5;248m"
        panel = [" " * 60 + bar + "✕\x1b[39m", " ❯ how many lakes?" + " " * 42 + bar + " ↑", " " * 60 + bar + "│\x1b[39m", " ⏺ Three, and one of them" + " " * 35 + bar + "│\x1b[39m",
                 "   is a reservoir." + " " * 43 + "┃", "" + " " * 60 + "┃", "   │ a │ table │" + " " * 44 + bar + "│\x1b[39m",
                 "   The end." + " " * 48 + bar + " ↓", " " + bar + "↑ 3 more · ↓ 20 more\x1b[39m", "─" * 61, " ❯ Ask a side question ⏎", "─" * 61, FOCUSED]
        chat = ["  a reply │ with a bar"] + [""] * (len(panel) - 1)
        server.tm = lambda *a, **k: "\n".join(l.ljust(W) + g + p for l, p in zip(chat, panel)) + "\n" + "─" * 150 + "\n❯ \n" + "─" * 150
        p = server.side_panel("t.1")
        self.assertEqual(bare(p), {"focused": True, "answering": False, "tabs": [], "sel": None, "box": ""})
        self.assertEqual(server.side_last(p["body"]), {"q": "how many lakes?", "a": "Three, and one of them is a reservoir.\n\n│ a │ table │ The end.", "more": True})
        self.assertNotIn("┃", server.chat_side(server.tm()))

    def test_a_first_question_opens_a_side_chat_and_hands_the_keyboard_back(self):
        t = self.use(BtwTerm())
        self.assertIsNone(server.btw_ask("t.1", "where is\nthe onboarding built?"))
        self.assertEqual((t.tabs, t.focused, t.sent), ([["where is the onboarding built?"]], False, []))

    def test_a_follow_up_goes_to_the_newest_side_chat(self):
        t = self.use(BtwTerm(tabs=["rivers", "lakes"]))
        self.assertIsNone(server.btw_ask("t.1", "and the deepest?"))
        self.assertEqual((t.tabs, t.focused), ([["rivers"], ["lakes", "and the deepest?"]], False))

    def test_a_follow_up_reaches_the_newest_side_chat_when_another_tab_shows(self):
        t = self.use(BtwTerm(tabs=["rivers", "lakes", "hills"], sel=0))
        self.assertIsNone(server.btw_ask("t.1", "and the highest?"))
        self.assertEqual((t.tabs, t.focused), ([["rivers"], ["lakes"], ["hills", "and the highest?"]], False))

    def test_the_keyboard_comes_back_from_any_tab(self):  # ctrl+x tab only steps through the tabs; Esc goes straight back
        for sel in range(3):
            for answering in (False, True):  # an answer being written isn't stopped: no Esc
                t = self.use(BtwTerm(tabs=["rivers", "lakes", "hills"], sel=sel, focused=True)); t.entry, t.answering = sel, answering
                self.assertTrue(server.focus_chat("t.1")); self.assertFalse(t.focused); self.assertEqual(t.tabs, [["rivers"], ["lakes"], ["hills"]])
                self.assertEqual("Escape" in t.keys, not answering)

    def test_a_follow_up_in_a_slow_terminal_is_asked_once_and_reported_sent(self):  # the panel took over 0.3 s to redraw
        t = self.use(LateTerm(tabs=["rivers", "lakes"]))
        self.assertIsNone(server.btw_ask("t.1", "and the deepest?"))
        self.assertEqual((t.tabs, t.focused), ([["rivers"], ["lakes", "and the deepest?"]], False))
        self.assertNotIn("Escape", t.keys)  # it's answering: a second Esc, pressed on a stale screen, would stop the chat's reply

    def test_a_follow_up_answered_in_a_narrow_panel_is_reported_sent(self):  # its key hints lose "ctrl+x x to close" while it answers
        t = self.use(LateTerm(tabs=["rivers", "lakes"])); t.answer_keys = CUT
        self.assertIsNone(server.btw_ask("t.1", "and the deepest?"))
        self.assertEqual((t.tabs, t.focused), ([["rivers"], ["lakes", "and the deepest?"]], False)); self.assertNotIn("Escape", t.keys)
        t.focused = t.answering = True; t.sel = 1; self.assertEqual(bare(server.side_panel("t.1")), {"focused": True, "answering": True, "tabs": ["rivers", "lakes"], "sel": 1, "box": ""})

    def test_a_follow_up_answered_before_the_deck_looks_is_reported_sent(self):  # "reply with just OK": never seen answering
        t = self.use(LateTerm(tabs=["rivers", "lakes"])); t.quick = True
        self.assertIsNone(server.btw_ask("t.1", "and the deepest?"))
        self.assertEqual((t.tabs, t.focused), ([["rivers"], ["lakes", "and the deepest?"]], False))

    def test_a_first_question_in_a_slow_terminal_opens_once_and_hands_the_keyboard_back(self):
        t = self.use(LateTerm())
        self.assertIsNone(server.btw_ask("t.1", "where is the onboarding built?"))
        self.assertEqual((t.tabs, t.focused, t.sent), ([["where is the onboarding built?"]], False, []))

    def test_the_keyboard_comes_back_with_one_key_in_a_slow_terminal(self):
        t = self.use(LateTerm(tabs=["rivers"], focused=True)); t.entry = 0
        self.assertTrue(server.focus_chat("t.1")); self.assertEqual(t.keys, ["Escape"])

    def test_new_starts_a_side_chat_even_with_one_open(self):
        t = self.use(BtwTerm(tabs=["rivers"]))
        self.assertIsNone(server.btw_ask("t.1", "mountains?", new=True)); self.assertEqual(t.tabs, [["rivers"], ["mountains?"]])

    def test_text_in_the_chats_box_is_kept_and_nothing_is_asked(self):
        t = self.use(BtwTerm(box="half a thought"))
        self.assertIn("message box", server.btw_ask("t.1", "mountains?")); self.assertEqual((t.tabs, t.box), ([], "half a thought"))

    def test_close_closes_every_side_chat_in_the_terminal(self):
        t = self.use(BtwTerm(tabs=["rivers", "lakes", "hills"]))
        self.assertIsNone(server.btw_close("t.1")); self.assertEqual((t.tabs, t.box, t.sent), ([], "", []))

    def test_close_shows_a_hidden_panel_first(self):
        t = self.use(BtwTerm(tabs=["rivers"], hidden=True))
        self.assertIsNone(server.btw_close("t.1", hidden=True)); self.assertEqual(t.tabs, [])

    def test_send_puts_a_side_chats_last_answer_in_the_chat_and_sends_it(self):
        t = self.use(BtwTerm(tabs=["rivers", "lakes"])); t.tabs[0].append("how long?")
        self.assertIsNone(server.btw_act("t.1", "send", 0, 2))
        self.assertEqual(len(t.sent), 1); self.assertTrue(t.sent[0].startswith("From a side chat. The question:\n> how long?"))
        self.assertEqual((t.box, t.focused, t.tabs), ("", False, [["rivers", "how long?"], ["lakes"]]))

    def test_send_never_sends_a_stashed_draft_that_comes_back(self):
        t = self.use(BtwTerm(tabs=["rivers"])); t.stashed = "an older draft"
        self.assertIsNone(server.btw_act("t.1", "send", 0, 1))
        self.assertEqual(len(t.sent), 1); self.assertTrue(t.sent[0].startswith("From a side chat")); self.assertEqual(t.box, "an older draft")

    def test_send_waits_for_an_empty_message_box(self):
        t = self.use(BtwTerm(tabs=["rivers"], box="half a thought"))
        self.assertIn("message box", server.btw_act("t.1", "send", 0, 1)); self.assertEqual((t.sent, t.box), ([], "half a thought"))

    def test_fork_starts_one_on_the_chosen_side_chat(self):
        t = self.use(BtwTerm(tabs=["rivers", "lakes", "hills"]))
        self.assertIsNone(server.btw_act("t.1", "fork", 1, 3)); self.assertEqual((t.forks, t.focused, t.sent), ([1], False, []))

    def test_side_chats_that_dont_match_the_terminals_tabs_do_nothing(self):  # a tab whose first answer isn't saved yet
        t = self.use(BtwTerm(tabs=["rivers", "lakes"]))
        self.assertIn("match", server.btw_act("t.1", "fork", 0, 1)); self.assertEqual((t.forks, t.focused), ([], False))

class BtwChats(unittest.TestCase):
    def row(self, i, v): return json.dumps({"type": "system", "subtype": "informational", "content": "", "timestamp": "2026-12-18T14:26:59.731Z",
                                            "pluginRow": {"plugin": "cc-plugin-btw", "name": "state:kept", "data": {"key": "chat", "id": f"btw-{i}", "value": v}}}) + "\n"
    def test_side_chats_come_from_the_transcript(self):
        f = Path(TMP, "s.jsonl"); qa = lambda q, a: {"question": q, "answer": a, "calls": []}
        f.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}}) + "\n" + self.row(1, [qa("rivers?", "Nile")]) + self.row(2, [qa("lakes?", "Superior")]) + "not json\n")
        self.assertEqual(server.btw_chats(f), [{"id": "btw-1", "items": [{"q": "rivers?", "a": "Nile"}]}, {"id": "btw-2", "items": [{"q": "lakes?", "a": "Superior"}]}])
        with open(f, "a") as h: h.write(self.row(1, None) + self.row(2, [qa("lakes?", "Superior"), qa("deepest?", None)]) + self.row(10, [qa("hills?", "Pennines")]))
        self.assertEqual(server.btw_chats(f), [{"id": "btw-2", "items": [{"q": "lakes?", "a": "Superior"}, {"q": "deepest?", "a": None}]}, {"id": "btw-10", "items": [{"q": "hills?", "a": "Pennines"}]}])

class PromptBeside(unittest.TestCase):
    """A permission prompt asked while the panel shows: Claude Code draws the panel to its right behind a │ on every row, and the
    deck read the panel's lines into the question, the options ("Yes |────", "No | ❯ Ask a side question") and the command."""
    def test_the_panel_is_left_out_of_the_question(self):
        pad = lambda l: l + " " * (70 - sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in l))  # 👤 takes two columns
        chat = ["⏺ Done. 👤 the tests passed.", "", "─" * 70, " Bash command", " Merge and test", "", "╌" * 70,
                " │ git merge --no-ff feature -m \"Merge\"", " │  && scripts/test.sh --filter 'A|B'", "╌" * 70, "",
                " This shell -c script runs rm and could not be checked", "", " Do you want to proceed?", " ❯ 1. Yes", "   2. No", "",
                " tab to amend · esc to cancel"]
        panel = ["   Your decisions still open", "   - Whether plain http:// images", "     should load?", "", "", "", "", "", "", "", "",
                 "   came in overnight.", "", " ↑ 70 more", "─" * 40, " ❯ Ask a side question", "─" * 40, "   ctrl+x tab to type here · /btw to hide"]
        def menu(scr):
            with mock.patch.object(server, "cap", lambda *a: scr), mock.patch.object(server, "perm_plain", lambda m: None):
                return server.pane_screen("t.1")["menu"]
        m = menu("\n".join(pad(c) + "│" + p for c, p in zip(chat, panel)))
        self.assertEqual((m["question"], [o["label"] for o in m["options"]]), ("Do you want to proceed?", ["Yes", "No"]))
        self.assertEqual(m, menu("\n".join(chat)))  # read as it is without the panel, command and all

class SideLive(unittest.TestCase):
    """bin/side-mod copies a chat's side questions to SIDE_DIR as they are asked and answered (Claude Code saves them to the transcript
    only when the chat's turn ends): each answer is read with its own question, not guessed from what the panel happens to show."""
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP)); self.f = self.dir / "s1.json"; self.log = self.dir / "log.jsonl"; self.log.write_text("")
        for p in (mock.patch.object(server, "SIDE_DIR", self.dir), mock.patch.object(server, "pid_sessions", lambda: {7: {"pid": 7, "sessionId": "s1", "startedAt": self.started}})):
            p.start(); self.addCleanup(p.stop)
        self.started = (time.time() - 60) * 1000
    def write(self, **kw): self.f.write_text(json.dumps({"chats": {}, "waiting": {}, **kw}))
    def saved(self, id, value): self.log.write_text(self.log.read_text() + json.dumps({"pluginRow": {"plugin": "cc-plugin-btw", "data": {"key": "chat", "id": id, "value": value}}, "x": "state:kept"}) + "\n")
    view = lambda self: server.btw_view("s1", self.log)

    def test_each_answer_comes_with_its_question_while_the_next_waits(self):
        self.write(chats={"btw-1": [{"question": "986 or 928?", "answer": "A long QA table.", "calls": []}]}, waiting={"btw-1": ["safe to add an inbox?", "and then?"]})
        self.assertEqual(self.view(), ([{"id": "btw-1", "items": [{"q": "986 or 928?", "a": "A long QA table."}, {"q": "safe to add an inbox?", "a": None, "waiting": True},
                                                                  {"q": "and then?", "a": None, "waiting": True}]}], True))

    def test_a_new_side_chat_shows_before_its_first_answer(self):
        self.write(chats={"btw-10": [{"question": "a", "answer": "b"}]}, waiting={"btw-10": [], "btw-2": ["first"]})
        self.assertEqual([(c["id"], len(c["items"])) for c in self.view()[0]], [("btw-2", 1), ("btw-10", 1)])

    def test_the_mods_copy_wins_over_the_transcript_and_a_closed_chat_goes(self):
        self.saved("btw-1", [{"question": "old", "answer": "x"}]); self.saved("btw-2", [{"question": "kept", "answer": "y"}])
        self.write(chats={"btw-1": None}, waiting={"btw-1": []})
        self.assertEqual(self.view(), ([{"id": "btw-2", "items": [{"q": "kept", "a": "y"}]}], True))

    def test_a_copy_from_an_earlier_run_is_not_live(self):  # resumed without the mod: the transcript is newer
        self.saved("btw-1", [{"question": "new", "answer": "z"}]); self.write(chats={"btw-1": [{"question": "old", "answer": "x"}]})
        self.started = (time.time() + 60) * 1000
        self.assertEqual(self.view(), ([{"id": "btw-1", "items": [{"q": "new", "a": "z"}]}], False))
        self.f.unlink(); self.assertFalse(self.view()[1])

    def test_a_chat_the_deck_starts_loads_the_mod(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_PLUGIN_DIRS": "/mine"}): e = server.side_env()
        self.assertIn(f"CLAUDE_CODE_PLUGIN_DIRS=/mine:{server.SIDE_MOD}", e); self.assertIn(f"DECK_SIDE_DIR={self.dir}", e)

class Output(unittest.TestCase):
    """What a background command has printed shows on its row, so following a test run needs no terminal."""
    def run_(self, cmd, log):
        with open(log, "w") as h: p = subprocess.Popen(["/bin/sh", "-c", cmd], stdout=h)
        self.addCleanup(p.wait); self.addCleanup(p.kill); return p
    def out(self, p, want):
        def look():
            kids = [int(x) for x in subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()]
            o = server.proc_output([{"pid": p.pid, "kids": [{"pid": k} for k in kids]}]).get(p.pid); return o if o and want in o["text"] else None
        return until(look, 10)
    def test_the_end_of_its_output_without_colours_or_redrawn_lines(self):
        d = Path(tempfile.mkdtemp(dir=TMP)); p = self.run_(r"printf 'one\n10%%\r90%%\n\033[32mpassed\033[0m 3\n'; sleep 20 & wait", d / "a.output"); self.addCleanup(subprocess.run, ["pkill", "-P", str(p.pid)])
        o = self.out(p, "passed"); self.assertEqual(o["text"], "one\n90%\npassed 3"); self.assertLess(o["ago"], 15)
    def test_a_command_that_writes_its_own_log(self):
        d = Path(tempfile.mkdtemp(dir=TMP)); p = self.run_(f"(echo from the log; exec sleep 20) > {d}/own.log & wait", d / "b.output"); self.addCleanup(subprocess.run, ["pkill", "-P", str(p.pid)])
        self.assertEqual((self.out(p, "log") or {}).get("text"), "from the log")
    def test_a_command_waiting_on_a_log_shows_that_log(self):
        d = Path(tempfile.mkdtemp(dir=TMP)); (d / "run.log").write_text("[66/68] built\n"); os.symlink("/dev/zero", d / "z.log")
        o = server.proc_output([{"pid": os.getpid(), "kids": [], "cmd": f"until grep -q done {d}/run.log; do sleep 9; done; cat {d}/z.log {d}/gone.log"}])[os.getpid()]
        self.assertEqual((o["text"], o["file"]), ("[66/68] built", "run.log"))

if __name__ == "__main__": unittest.main()
