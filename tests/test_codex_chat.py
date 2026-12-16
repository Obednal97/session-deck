"""Codex chats in the chat view: items from Codex's rollout files, the pane's own rollout, and its approval menus read off the screen."""
import json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckcodextest", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude", DECK_FOLDERS=TMP)
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
server.UPL, server.PUSH_FILE, server.RMIR = Path(TMP, "uploads"), Path(TMP, "push.json"), Path(TMP, "remote")  # never the live deck's
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(TMUX_SOCKS=["deckcodextest"], TMUXDIR=Path(TMP) / f"tmux-{os.getuid()}", launchd_run=lambda *a, **k: None,
    PROJ=Path(TMP, "projects"), CATCHUP_DIR=Path(TMP, "catchup"), UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote")),
    after=lambda: subprocess.run(["tmux", "-L", "deckcodextest", "kill-server"], capture_output=True))

CH = Path(TMP, "codex")
SID = "01a20000-0000-7000-8000-000000000001"
CWD = str(Path(TMP, "demo").resolve())

def rec(kind, payload, ts="2026-12-01T10:00:00.000Z"): return json.dumps({"timestamp": ts, "type": kind, "payload": payload}, separators=(",", ":")) + "\n"
def done(item, ts="2026-12-01T10:00:01.000Z"): return rec("event_msg", {"type": "item_completed", "thread_id": SID, "turn_id": "t1", "item": item}, ts)
def meta(sid=SID, cwd=CWD, ts="2026-12-01T10:00:00.000Z"):
    return rec("session_meta", {"id": sid, "session_id": sid, "timestamp": ts, "cwd": cwd, "originator": "codex-tui", "cli_version": "0.177.4",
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

def rollout(sid=SID, body=None, day="2026/12/01", cwd=CWD, ts="2026-12-01T10:00:00.000Z"):
    f = CH / "sessions" / day / f"rollout-{day.replace('/', '-')}T10-00-00-{sid}.jsonl"; f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body if body is not None else meta(sid, cwd, ts)); return f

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

class Match(unittest.TestCase):
    """A Codex pane's own rollout: the file its process has open (a chat run without the shared background server, as the deck starts
    them), else the newest for its folder created since it started that no other pane has (the shared server writes every chat's file)."""
    def setUp(self):
        import shutil; shutil.rmtree(CH, ignore_errors=True); os.environ["CODEX_HOME"] = str(CH); server._cxm.clear()
        self.now = time.time(); day = time.strftime("%Y/%m/%d")
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))
        self.old = rollout("01a20000-0000-7000-8000-0000000000a1", day=day, ts=iso(self.now - 3600))  # an earlier chat in the folder
        self.mine = rollout("01a20000-0000-7000-8000-0000000000a2", day=day, ts=iso(self.now - 50))
        self.other = rollout("01a20000-0000-7000-8000-0000000000a3", day=day, cwd="/work/other", ts=iso(self.now - 40))
        self.held = rollout("01a20000-0000-7000-8000-0000000000a4", day=day, ts=iso(self.now - 20))
        for f, t in ((self.old, 3600), (self.mine, 30), (self.other, 10), (self.held, 5)): os.utime(f, (self.now - t, self.now - t))

    def test_open_file_wins_then_folder_and_start_time(self):
        with mock.patch.object(server, "age", lambda pid: {1: 100, 2: 60}[pid]):
            got = server.codex_match([(0, 1, CWD, None, None), (1, 2, CWD, self.held, None)])
        self.assertEqual(got, {0: self.mine, 1: self.held})  # the held file is pane 1's even though it's the newest in the folder

    def test_newest_process_never_takes_an_older_chats_file(self):
        with mock.patch.object(server, "age", lambda pid: {1: 7200, 2: 30}[pid]):
            self.assertEqual(server.codex_match([(0, 1, CWD, None, None), (1, 2, CWD, None, None)]), {0: self.mine, 1: self.held})
        with mock.patch.object(server, "age", lambda pid: 30):
            self.assertEqual(server.codex_match([(0, 1, CWD, None, None)]), {0: self.held})  # started 30 s ago: only the chat made since
        with mock.patch.object(server, "age", lambda pid: 10):
            self.assertEqual(server.codex_match([(0, 1, CWD, None, None)]), {})  # nothing asked yet: Codex writes the file with the first message
        with mock.patch.object(server, "age", lambda pid: 7200):
            self.assertEqual(server.codex_match([(0, 1, "/work/none", None, None)]), {})

    def test_the_name_under_the_box_picks_between_chats_in_one_folder(self):
        (CH / "session_index.jsonl").write_text(json.dumps({"id": "01a20000-0000-7000-8000-0000000000a2", "thread_name": "Tidy the release notes"}) + "\n")
        with mock.patch.object(server, "age", lambda pid: 60):
            self.assertEqual(server.codex_match([(0, 1, CWD, None, "Tidy the release\u2026")]), {0: self.mine})
            self.assertEqual(server.codex_match([(0, 1, CWD, None, None)]), {0: self.held})

    def test_proc_reads_cwd_and_open_rollout_from_one_lsof(self):
        out = f"p42\nfcwd\nn{CWD}\nftxt\nn/opt/codex\nf45\nn{self.mine}\nf7\nn->0x1\n"
        with mock.patch.object(server, "run", lambda *a, **k: out) as r:
            self.assertEqual(server.codex_proc(42), (CWD, self.mine))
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
        self.assertEqual((m["selected"], m["mode"], m["amend"]), (0, "arrows", False))
        self.assertEqual(m["detail"], "Environment: local\nReason: May I create notes.txt in the read-only workspace?\n$ printf '%s\\n' hello > notes.txt")

    def test_edit_approval_leaves_the_chat_above_out(self):
        m = server.codex_menu(PATCH)
        self.assertEqual((m["question"], m["selected"]), ("Would you like to make the following edits?", 1))
        self.assertEqual(m["detail"], "Description: Apply proposed file edits\nDestination: /work/demo/README.md")

    def test_trust_and_update_screens(self):
        m = server.codex_menu(TRUST)
        self.assertEqual((m["question"], [o["label"] for o in m["options"]]), ("Trust this folder?", ["Trust and continue", "Back to Agent Command Center"]))
        self.assertTrue(m["detail"].startswith("Folder access\n/work/demo\nCodex can read, edit, and run files here")); self.assertTrue(m["detail"].endswith("decision will be saved."))
        m = server.codex_menu(UPDATE)
        self.assertEqual((m["question"], m["detail"], len(m["options"])), ("Update available · 0.177.4 → 0.178.0", "Release notes: https://example.com/codex/releases", 3))

    def test_wrapped_option(self):
        s = APPROVE.replace("(p)\n", "\n     hello > notes.txt` (p)\n").replace("start with `printf '%s\\n' hello > notes.txt`", "start with `printf '%s\\n'")
        self.assertEqual(server.codex_menu(s)["options"][1]["label"], "Yes, and don't ask again for commands that start with `printf '%s\\n' hello > notes.txt`")

    def test_no_menu(self):
        for s in (IDLE, WORKING, HEAD, "", "› 1. a quoted list\n  2. in a reply\n\nPress enter to send", "› 3. not from one\n  4. b\n\n  enter continue"):
            self.assertIsNone(server.codex_menu(s), s[-40:])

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

if __name__ == "__main__": unittest.main()
