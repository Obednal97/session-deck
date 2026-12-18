"""Codex chats in the chat view: items from Codex's rollout files, the pane's own rollout, and its approval menus read off the screen."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import boot, sandbox, serve
TMP = tempfile.mkdtemp()
server = boot(TMP, "deckcodextest")
setUpModule, tearDownModule = sandbox(server, TMP, "deckcodextest", PROJ=Path(TMP, "projects"), CATCHUP_DIR=Path(TMP, "catchup"))

CH = Path(TMP, "codex")
SID = "01a20000-0000-7000-8000-000000000001"
CWD = str(Path(TMP, "demo").resolve())

def rec(kind, payload, ts="2026-12-01T10:00:00.000Z"): return json.dumps({"timestamp": ts, "type": kind, "payload": payload}, separators=(",", ":")) + "\n"
def done(item, ts="2026-12-01T10:00:01.000Z"): return rec("event_msg", {"type": "item_completed", "thread_id": SID, "turn_id": "t1", "item": item}, ts)
def meta(sid=SID, cwd=CWD, ts="2026-12-01T10:00:00.000Z", orig="codex-tui", src="user"):
    return rec("session_meta", {"id": sid, "session_id": sid, "timestamp": ts, "cwd": cwd, "originator": orig, "thread_source": src, "cli_version": "0.177.4",
                                "base_instructions": {"text": "You are a coding agent."}, "git": {"branch": "main"}}, ts)

TURN = (meta()
        + rec("event_msg", {"type": "task_started", "turn_id": "t1"})
        + rec("response_item", {"type": "additional_tools", "role": "developer", "tools": []})
        + rec("response_item", {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "<permissions instructions>sandbox</permissions instructions>"}]})
        + rec("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context><cwd>/work/demo</cwd></environment_context>"}]})
        + rec("world_state", {"full": True, "state": {}}) + rec("turn_context", {"turn_id": "t1", "cwd": CWD, "model": "example-model"})
        + rec("response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix the greeting in README.md"}]})
        + done({"type": "UserMessage", "id": "u1", "content": [{"type": "text", "text": "Fix the greeting in README.md", "text_elements": []}]})
        + done({"type": "AgentMessage", "id": "m1", "content": [{"type": "Text", "text": "I'll check the file first."}], "phase": "commentary"})
        + rec("response_item", {"type": "message", "role": "assistant", "id": "m1", "content": [{"type": "output_text", "text": "I'll check the file first."}], "phase": "commentary"})
        + rec("response_item", {"type": "reasoning", "summary": [], "content": None, "encrypted_content": "x"})
        + rec("response_item", {"type": "custom_tool_call", "call_id": "c1", "name": "exec", "input": "text(await tools.exec_command({cmd:\"cat README.md\"}));"})
        + rec("response_item", {"type": "function_call", "call_id": "c2", "name": "shell", "arguments": "{\"command\":[\"cat\",\"README.md\"]}"})
        + rec("response_item", {"type": "local_shell_call", "call_id": "c3", "action": {"type": "exec", "command": ["ls"]}})
        + rec("response_item", {"type": "web_search_call", "action": {"type": "search", "query": "example"}})
        + rec("response_item", {"type": "function_call_output", "call_id": "c2", "output": "hello"})
        + done({"type": "CommandExecution", "id": "exec-1", "command": ["/bin/zsh", "-lc", "cat README.md"], "cwd": "file://" + CWD, "status": "completed",
                "aggregated_output": "hello\n", "exit_code": 0})
        + rec("response_item", {"type": "custom_tool_call_output", "call_id": "c1", "output": [{"type": "input_text", "text": "Script completed"}]})
        + done({"type": "CommandExecution", "id": "exec-2", "command": ["/bin/zsh", "-lc", "npm test"], "status": "completed", "aggregated_output": "1 failing\n", "exit_code": 1})
        + done({"type": "FileChange", "id": "exec-3", "status": "completed", "stdout": "Success.", "stderr": "", "changes": {
                CWD + "/README.md": {"type": "update", "unified_diff": "@@ -1 +1 @@\n-hello\n+hello world\n", "move_path": None},
                CWD + "/notes.txt": {"type": "add", "content": "one\ntwo\n"}}})
        + done({"type": "Reasoning", "id": "r1", "summary_text": ["thinking"]})
        + done({"type": "AgentMessage", "id": "m2", "content": [{"type": "Text", "text": "Changed it. The report is in `out/report.pdf`."}], "phase": "final_answer"})
        + rec("response_item", {"type": "message", "role": "assistant", "id": "m2", "content": [{"type": "output_text", "text": "Changed it."}], "phase": "final_answer"})
        + rec("event_msg", {"type": "token_count", "rate_limits": {}}) + rec("event_msg", {"type": "task_complete", "turn_id": "t1", "last_agent_message": "Changed it."}))

def rollout(sid=SID, body=None, day="2026/12/01", cwd=CWD, ts="2026-12-01T10:00:00.000Z", **k):
    f = CH / "sessions" / day / f"rollout-{day.replace('/', '-')}T10-00-00-{sid}.jsonl"; f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body if body is not None else meta(sid, cwd, ts, **k)); return f

class Items(unittest.TestCase):
    def setUp(self):
        import shutil; shutil.rmtree(CH, ignore_errors=True); os.environ["CODEX_HOME"] = str(CH); server._cxf.clear(); server._cxm.clear()
        Path(CWD, "out").mkdir(parents=True, exist_ok=True); Path(CWD, "out/report.pdf").write_bytes(b"%PDF-1.4")
        self.f = rollout(body=TURN)

    def test_maps_thread_items_to_chat_items(self):
        its = server.messages(self.f, 0)
        self.assertEqual([(i["role"], i["kind"], i.get("name")) for i in its],
                         [("user", "text", None), ("assistant", "text", None), ("assistant", "tool", "Bash"), ("assistant", "tool", "Bash"),
                          ("assistant", "tool", "Edit"), ("assistant", "tool", "Write"), ("assistant", "text", None)])  # no echoes of the raw model records
        u, c1, c2, e, w, r = its[0], its[2], its[3], its[4], its[5], its[6]
        self.assertEqual((u["text"], u["ts"]), ("Fix the greeting in README.md", "2026-12-01T10:00:01.000Z"))
        self.assertEqual((c1["summary"], c1["result"]), ("cat README.md", "hello\n"))
        self.assertEqual(c2["result"], "Exit code 1\n1 failing\n")
        self.assertEqual((e["summary"], e["diff"], e["add"], e["del"]), (CWD + "/README.md", "@@@ -1 +1 @@\n-hello\n+hello world", 1, 1))
        self.assertEqual((w["summary"], w["diff"], w["add"]), (CWD + "/notes.txt", "@@@ -0,0 +1,2 @@\n+one\n+two", 2))
        self.assertEqual(r["files"][0]["name"], "report.pdf")  # a file named in the reply, against the chat's folder

    def test_parses_only_what_was_appended(self):
        n = len(server.messages(self.f, 0))
        with open(self.f, "a") as fh: fh.write(done({"type": "UserMessage", "id": "u2", "content": [{"type": "text", "text": "Thanks"}]}))
        its = server.messages(self.f, 0); self.assertEqual((len(its), its[-1]["text"]), (n + 1, "Thanks"))

    def test_session_id_finds_the_rollout(self):
        self.assertEqual(server.find_file(SID), self.f); self.assertEqual(server.sid_of(self.f), SID)
        self.assertEqual(server.chat_file(SID), self.f)
        self.assertIsNone(server.find_file("01a20000-0000-7000-8000-00000000ffff"))

    def test_full_diff_and_info(self):
        self.assertEqual(server.full_tool_diff(self.f, "exec-3-f0"), "@@@ -1 +1 @@\n-hello\n+hello world")
        self.assertIsNone(server.full_tool_diff(self.f, "exec-9-f0"))
        d = server.info(self.f)
        self.assertEqual((d["session"], d["cwd"], d["version"], d["branch"], d["prompts"], d["replies"], d["tools"]), (SID, CWD, "0.177.4", "main", 1, 2, 4))

    def test_title_from_codex_index_else_first_ask(self):
        self.assertEqual(server.codex_title(self.f), "Fix the greeting in README.md")
        (CH / "session_index.jsonl").write_text(json.dumps({"id": SID, "thread_name": "Fix greeting"}) + "\n")
        self.assertEqual(server.codex_title(self.f), "Fix greeting")

    def test_catchup_reads_codex_items(self):
        t = server.catchup_input(self.f, CWD)
        self.assertIn("Latest request:\nFix the greeting in README.md", t)
        self.assertIn("- Bash: npm test → Exit code 1", t); self.assertIn("- Edit: " + CWD + "/README.md", t)
        self.assertTrue(t.endswith("Changed it. The report is in `out/report.pdf`."))
        old, ran = server.CATCHUP_CMD, []
        try:
            server.CATCHUP_CMD = ["true"]
            with mock.patch.object(server, "make_catchup", lambda sid, cwd=None: ran.append(sid)):
                server.kick_catchup({"engine": "codex", "session": SID, "cwd": CWD}); time.sleep(0.2)
        finally: server.CATCHUP_CMD = old
        self.assertEqual(ran, [SID])

class Title(unittest.TestCase):
    def setUp(self):
        import shutil; shutil.rmtree(CH, ignore_errors=True); os.environ["CODEX_HOME"] = str(CH); server._cache.clear()
    def test_cached_until_the_index_or_the_rollout_changes(self):
        f, idx = rollout(), CH / "session_index.jsonl"
        idx.write_text(json.dumps({"id": SID, "thread_name": "First name"}) + "\n")
        reads, real = [], open
        with mock.patch("builtins.open", lambda *a, **k: reads.append(a[0]) or real(*a, **k)):
            self.assertEqual([server.codex_title(f), server.codex_title(f)], ["First name", "First name"])
            self.assertEqual(sum(str(r) == str(idx) for r in reads), 1)
            idx.write_text(json.dumps({"id": SID, "thread_name": "Second name"}) + "\n"); os.utime(idx, (time.time() + 5, time.time() + 5))
            self.assertEqual(server.codex_title(f), "Second name")

class Match(unittest.TestCase):
    """A Codex pane's own rollout, never a guess: the id `codex resume` was given, the file its process holds open, a match made before,
    else the one TUI chat for its folder that began within 10 s of the process starting (or of a start-up question going), when it is the
    only such file for that pane and that pane the only one it could be."""
    def setUp(self):
        import shutil; shutil.rmtree(CH, ignore_errors=True); os.environ["CODEX_HOME"] = str(CH); server._cxm.clear(); server._cxf.clear()
        server._cxpin.clear(); server._cxdlg.clear()
        self.t = time.time() - 600; day = time.strftime("%Y/%m/%d")
        self.mk = lambda n, dt, cwd=CWD, **k: rollout(f"01a20000-0000-7000-8000-0000000000{n}", day=day, cwd=cwd, ts=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self.t + dt)), **k)
    def match(self, panes, starts):  # panes: (index, pid, folder, held file, command line[, the chat name under its box])
        with mock.patch.object(server, "started", lambda pid: self.t + starts[pid]): return server.codex_match([x + (None,) * (6 - len(x)) for x in panes])

    def test_pairs_by_start_time_and_folder(self):
        a, b = self.mk("a1", 4), self.mk("a2", 64)
        self.mk("a3", 5, cwd="/work/other"); self.mk("a4", -300)  # another folder; an earlier chat
        self.assertEqual(self.match([(0, 1, CWD, None, "codex"), (1, 2, CWD, None, "codex")], {1: 0, 2: 60}), {0: a, 1: b})
        self.assertEqual(self.match([(0, 3, CWD, None, "codex")], {3: 100}), {})  # nothing began near its start

    def test_only_tui_chats_the_user_started(self):
        self.mk("b1", 3, orig="codex_exec"); self.mk("b2", 4, src="subagent")
        self.assertEqual(self.match([(0, 1, CWD, None, "codex")], {1: 0}), {})
        c = self.mk("b3", 5); server._cxm.clear()
        self.assertEqual(self.match([(0, 1, CWD, None, "codex")], {1: 0}), {0: c})

    def test_ambiguous_attaches_nothing(self):
        self.mk("c1", 5); self.mk("c2", 6)
        self.assertEqual(self.match([(0, 1, CWD, None, "codex")], {1: 0}), {0: None})  # two files fit one chat: flagged, not guessed
        self.assertEqual(self.match([(0, 1, CWD, None, "codex"), (1, 2, CWD, None, "codex")], {1: 0, 2: 3}), {0: None, 1: None})  # and both chats

    def test_resume_id_open_file_and_sticky(self):
        r, held, a = self.mk("d1", -9000), self.mk("d2", -8000), self.mk("d3", 4)
        self.assertEqual(self.match([(0, 1, CWD, None, f"codex resume {server.sid_of(r)}"), (1, 2, CWD, held, "codex"), (2, 3, CWD, None, "codex")], {1: 0, 2: 0, 3: 0}),
                         {0: r, 1: held, 2: a})
        self.mk("d4", 5)  # now two would fit pane 2, but its match holds
        self.assertEqual(self.match([(2, 3, CWD, None, "codex")], {3: 0}), {2: a})
        self.match([], {}); self.assertEqual(self.match([(2, 3, CWD, None, "codex")], {3: 0}), {2: None})  # a pid that has gone is forgotten

    def test_start_up_question_moves_the_window(self):
        a = self.mk("e1", 90)  # the update question sat for a minute and a half
        self.assertEqual(self.match([(0, 1, CWD, None, "codex")], {1: 0}), {})  # nothing in its own window: the start screen, not "can't tell"
        server._cxdlg[1] = self.t + 88; self.mk("e2", 3)  # last seen at 88 s: the window is 86-98 s, so a chat begun near the start isn't its
        self.assertEqual(self.match([(0, 1, CWD, None, "codex")], {1: 0}), {0: a})

    def test_new_chat_inside_codex_drops_the_match(self):
        CH.mkdir(parents=True, exist_ok=True); (CH / "session_index.jsonl").write_text(json.dumps({"id": "01a20000-0000-7000-8000-0000000000g1", "thread_name": "Tidy the notes"}) + "\n")
        a = self.mk("g1", 4); pane = lambda n: [(0, 1, CWD, None, "codex", n)]
        self.assertEqual(self.match(pane(None), {1: 0}), {0: a})  # before Codex names it
        self.assertEqual(self.match(pane("Tidy the\u2026"), {1: 0}), {0: a})  # its name, cut short under the box
        self.assertEqual(self.match(pane(None), {1: 0}), {0: a})  # /new: once could be a read between Codex naming it and showing the name
        self.assertEqual(self.match(pane(None), {1: 0}), {0: None})  # twice: its chat changed, so not the old history
        b = self.mk("g2", 601)  # the new chat began after the old one was last showing (now, ~600 s in)
        self.assertEqual(self.match(pane(None), {1: 0}), {0: b})
        self.assertEqual(self.match(pane("Something else"), {1: 0}), {0: b}); self.assertEqual(self.match(pane("Something else"), {1: 0}), {0: None})  # /resume

    def test_proc_reads_cwd_and_open_rollout_from_one_lsof(self):
        mine = self.mk("f1", 0)
        out = f"p42\nfcwd\nn{CWD}\nftxt\nn/opt/codex\nf45\nn{mine}\nf7\nn->0x1\n"
        with mock.patch.object(server, "run", lambda *a, **k: out):
            self.assertEqual(server.codex_proc(42), (CWD, mine))
        with mock.patch.object(server, "run", lambda *a, **k: f"p42\nfcwd\nn{CWD}\n"):
            self.assertEqual(server.codex_proc(42), (CWD, None))

# Screens as Codex 0.177 draws them in a 120-column pane, with example paths and commands.
HEAD = """  >_ OpenAI Codex (v0.177.4)
     /work/demo

› Can you check the build?

• I'll run the build.

"""
APPROVE = HEAD + """    ▸ Running printf '%s\\n' hello > notes.txt

  Would you like to run the following command?

  Environment: local

  Reason: May I create notes.txt in the read-only workspace?

  $ printf '%s\\n' hello > notes.txt

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `printf '%s\\n' hello > notes.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel



"""
PATCH = HEAD + """• Edited README.md (+1 -1)
    1 -hello
    1 +hello world?
    + Show details

  Would you like to make the following edits?

  Description: Apply proposed file edits

  Destination: /work/demo/README.md

  1. Yes, proceed (y)
› 2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
TRUST = """
  Folder access

  /work/demo

  Trust this folder? Codex can read, edit, and run files here, subject to your permission settings. Folder settings
  can run code automatically, even without a model request. Continue only if you trust these files. Your trust
  decision will be saved.

› 1. Trust and continue
  2. Back to Agent Command Center

  enter continue · esc back · ⌃c quit
"""
UPDATE = """
  Update available · 0.177.4 → 0.178.0

  Release notes: https://example.com/codex/releases

› 1. Update now (runs `brew upgrade --cask codex`)
  2. Skip
  3. Skip until next version

  enter continue · esc skip
"""
RULE = "─" * 120
IDLE = HEAD + f"""• Done: the build passes?

{RULE}
› Ask Codex to do anything
{RULE}
  Example-Model default · /work/demo · Check the build
  ← for agents · ? for shortcuts
"""
WORKING = HEAD + f"""    ▸ Running npm run build

• Working (8s • esc to interrupt) · 1 background terminal running · /ps to view · /stop to close

{RULE}
› Ask Codex to do anything
{RULE}
  Example-Model default · /work/demo · Check the build
"""

class Menus(unittest.TestCase):
    def test_command_approval(self):
        m = server.codex_menu(APPROVE)
        self.assertEqual(m["question"], "Would you like to run the following command?")
        self.assertEqual([o["label"] for o in m["options"]], ["Yes, proceed", "Yes, and don't ask again for commands that start with `printf '%s\\n' hello > notes.txt`",
                                                             "No, and tell Codex what to do differently"])
        self.assertEqual((m["selected"], m["mode"], m["amend"]), (0, "keys", False))
        self.assertEqual([o["key"] for o in m["options"]], ["y", "p", "Escape"])  # each button presses its own key
        self.assertEqual(m["detail"], "Environment: local\nReason: May I create notes.txt in the read-only workspace?\n$ printf '%s\\n' hello > notes.txt")

    def test_edit_approval_leaves_the_chat_above_out(self):
        m = server.codex_menu(PATCH)
        self.assertEqual((m["question"], m["selected"], m["mode"]), ("Would you like to make the following edits?", 1, "keys"))
        self.assertEqual([o["key"] for o in m["options"]], ["y", "a", "Escape"])
        self.assertEqual(m["detail"], "Description: Apply proposed file edits\nDestination: /work/demo/README.md")

    def test_trust_and_update_screens(self):
        m = server.codex_menu(TRUST)
        self.assertEqual((m["question"], [o["label"] for o in m["options"]]), ("Trust this folder?", ["Trust and continue", "Back to Agent Command Center"]))
        self.assertTrue(m["detail"].startswith("Folder access\n/work/demo\nCodex can read, edit, and run files here")); self.assertTrue(m["detail"].endswith("decision will be saved."))
        self.assertEqual(m["mode"], "arrows")
        m = server.codex_menu(UPDATE)
        self.assertEqual((m["question"], m["detail"], len(m["options"]), m["mode"]), ("Update available · 0.177.4 → 0.178.0", "Release notes: https://example.com/codex/releases", 3, "arrows"))

    def test_only_one_marked_option_and_known_keys(self):
        self.assertIsNone(server.codex_menu(APPROVE.replace("  2. Yes", "› 2. Yes")))  # two marked: can't tell where the cursor is
        self.assertIsNone(server.codex_menu(APPROVE.replace("› 1. Yes", "  1. Yes")))  # none marked
        self.assertIsNone(server.codex_menu(APPROVE.replace(" (p)\n", "\n")))  # an approval option without its key: arrows only for trust and update

    def test_wrapped_option(self):
        s = APPROVE.replace("(p)\n", "\n     hello > notes.txt` (p)\n").replace("start with `printf '%s\\n' hello > notes.txt`", "start with `printf '%s\\n'")
        self.assertEqual(server.codex_menu(s)["options"][1]["label"], "Yes, and don't ask again for commands that start with `printf '%s\\n' hello > notes.txt`")

    def test_no_menu(self):
        for s in (IDLE, WORKING, HEAD, "", "› 1. a quoted list\n  2. in a reply\n\nPress enter to send", "› 3. not from one\n  4. b\n\n  enter continue"):
            self.assertIsNone(server.codex_menu(s), s[-40:])

    def test_a_numbered_message_in_the_history_is_not_a_question(self):
        s = IDLE.replace("• Done: the build passes?", "› 1. Tidy the notes\n  2. Run the tests\n\n• Done: the build passes?")
        with mock.patch.object(server, "tm", lambda *a, **k: s): self.assertEqual(server.codex_screen("x.1")["state"], None)

    def test_screen(self):
        with mock.patch.object(server, "tm", lambda *a, **k: WORKING), mock.patch.object(server, "perm_plain", lambda m: None):
            s = server.codex_screen("x.1")
        self.assertEqual((s["working"], s["status"], s["menu"], s["state"], s["model"], s["thread"]), (True, "Working (8s)", None, None, "Example-Model default", "Check the build"))
        with mock.patch.object(server, "tm", lambda *a, **k: APPROVE), mock.patch.object(server, "perm_plain", lambda m: {"what": "w", "options": []}):
            s = server.codex_screen("x.1")
        self.assertEqual((s["working"], s["state"], s["menu"]["plain"]), (False, "waiting", {"what": "w", "options": []}))
        self.assertEqual(server.attn({**s, "pane": "x.1"}), "needs")

    def test_status_and_choose_read_codex_screens(self):
        with mock.patch.object(server, "live_sessions", lambda: [{"pane": "x.1", "engine": "codex"}, {"pane": "x.2", "engine": "claude"}]), \
             mock.patch.object(server, "codex_screen", lambda p: "codex"), mock.patch.object(server, "pane_screen", lambda p: "claude"):
            self.assertEqual((server.screen("x.1"), server.screen("x.2")), ("codex", "claude"))

class Choose(unittest.TestCase):
    def test_the_detail_must_match_and_an_approval_gets_its_own_key(self):
        import http.client
        names = ("valid_pane", "remote_chats", "screen", "tm", "TOK")
        old, sent = {k: getattr(server, k) for k in names}, []
        m = server.codex_menu(APPROVE)
        server.valid_pane, server.remote_chats, server.screen, server.TOK = lambda p: True, lambda: [], lambda p: {"menu": m}, "cx-test"
        server.tm = lambda *a, **k: sent.append(a[-1]) or ""
        srv = serve()
        
        def post(**b):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=15)
            c.request("POST", "/api/choose", json.dumps({"pane": "t.1", "question": m["question"], "labels": [o["label"] for o in m["options"]], **b}),
                      {"X-Deck-Token": server.TOK, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
            return c.getresponse().status
        try: got = [post(index=2, detail="$ rm -rf /work/other"), post(index=2, detail=m["detail"])]
        finally: srv.shutdown(); srv.server_close(); [setattr(server, k, v) for k, v in old.items()]
        self.assertEqual((got, sent), ([409, 200], ["Escape"]))  # the same question about another command is another question

    def test_enter_only_once_the_cursor_is_seen_on_the_option(self):  # it pressed Enter wherever the arrows had left the cursor
        import http.client
        m = {"question": "Which one?", "detail": None, "options": [{"label": x} for x in "ABC"], "selected": 0, "mode": "arrows", "amend": False}
        names = ("valid_pane", "remote_chats", "screen", "tm", "TOK")
        old, sent, at = {k: getattr(server, k) for k in names}, [], []
        server.valid_pane, server.remote_chats, server.TOK = lambda p: True, lambda: [], "cx-test"
        server.screen = lambda p: {"menu": {**m, "selected": at[0] if at and sent else 0}}
        server.tm = lambda *a, **k: sent.append(a[-1]) or ""
        srv = serve()
        def post(i):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=15)
            c.request("POST", "/api/choose", json.dumps({"pane": "t.1", "question": "Which one?", "detail": None, "labels": ["A", "B", "C"], "index": i}),
                      {"X-Deck-Token": server.TOK, "Content-Type": "application/json", "Sec-Fetch-Site": "same-origin"})
            return c.getresponse().status
        try:
            at[:] = [1]; got = [post(2), list(sent)]  # the cursor stopped on B: a key went missing
            sent.clear(); at[:] = [2]; got += [post(2), list(sent)]
        finally: srv.shutdown(); srv.server_close(); [setattr(server, k, v) for k, v in old.items()]
        self.assertEqual(got, [409, ["Down", "Down"], 200, ["Down", "Down", "Enter"]])

class Box(unittest.TestCase):
    E = "\x1b[1m\x1b[39m›\x1b[0m "
    def scr(self, box): return f"\x1b[2mhistory\x1b[0m\n{RULE}\n{box}\n{RULE}\n  Example-Model default\n"
    def test_box(self):
        with mock.patch.object(server, "tm", lambda *a, **k: self.scr(self.E + "\x1b[2mAsk Codex to do anything\x1b[0m")): self.assertEqual(server.codex_box("x.1"), "")
        with mock.patch.object(server, "tm", lambda *a, **k: self.scr(self.E + "fix it\n  and test")): self.assertEqual(server.codex_box("x.1"), "fix it\n  and test")
        with mock.patch.object(server, "tm", lambda *a, **k: APPROVE): self.assertIsNone(server.codex_box("x.1"))

    def test_deliver_pastes_then_enter(self):
        sent, state = [], {"box": ""}
        def tm(key, *a, **k):
            if a[0] == "send-keys": sent.append(a[-1]); state["box"] = "" if a[-1] == "Enter" else state["box"]; return ""
            return self.scr(self.E + (state["box"] or "\x1b[2mAsk Codex to do anything"))
        def type_in(p, t): sent.append(("paste", t)); state["box"] = t; return True
        with mock.patch.object(server, "tm", tm), mock.patch.object(server, "type_in", type_in), mock.patch.object(server.time, "sleep", lambda s: None):
            self.assertIsNone(server.codex_deliver("x.1", "line one\nline two"))
            self.assertEqual(sent, [("paste", "line one\nline two"), "Enter"])
            state["box"] = "draft"; self.assertIn("text in the terminal", server.codex_deliver("x.1", "hi"))

    def test_a_retried_enter_never_answers_a_question_that_came_up(self):
        sent, reads = [], []
        def tm(key, *a, **k):
            if a[0] == "send-keys": sent.append(a[-1]); return ""
            reads.append(1)  # 1: empty box; 2: the pasted text, still there after Enter; 3: Codex took it and asks to run a command
            return self.scr(self.E + "\x1b[2mAsk Codex") if len(reads) == 1 else self.scr(self.E + "hi") if len(reads) == 2 else APPROVE
        with mock.patch.object(server, "tm", tm), mock.patch.object(server, "type_in", lambda p, t: sent.append("paste") or True), \
             mock.patch.object(server.time, "sleep", lambda s: None):
            self.assertIsNone(server.codex_deliver("x.1", "hi"))
        self.assertEqual(sent, ["paste", "Enter"])

if __name__ == "__main__": unittest.main()
