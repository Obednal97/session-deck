"""Workflow agents: Claude Code keeps a Workflow run's agents in <session>/subagents/workflows/<run id>/, not in subagents/."""
import json, os, sys, tempfile, time, unittest, uuid
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ.update(DECK_SECRETS=TMP, DECK_STORE=f"{TMP}/passkeys.json", DECK_PREFS=f"{TMP}/prefs.json", DECK_RP_ID="localhost", DECK_TS_USER="me@example.com",
                  DECK_TMUX_SOCKET="deckwftest", DECK_SHOW_TEST="1", DECK_DRYRUN="1", TMUX_TMPDIR=TMP, CLAUDE_CONFIG_DIR=f"{TMP}/claude",
                  DECK_FOLDERS=TMP, DECK_SSH_HOSTS=f"{TMP}/ssh-hosts.json")
for _k in ("TMUX", "TMUX_PANE"): os.environ.pop(_k, None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server
from tests.pins import pinned
setUpModule, tearDownModule = pinned(server, dict(PROJ=Path(TMP, "projects"), UPL=Path(TMP, "uploads"), PUSH_FILE=Path(TMP, "push.json"), RMIR=Path(TMP, "remote")))

def reply(ts, tools=1):
    return json.dumps({"type": "assistant", "timestamp": ts, "message": {"id": ts, "model": "m", "usage": {"input_tokens": 10, "output_tokens": 5},
                       "content": [{"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {}} for i in range(tools)]}}) + "\n"

class WorkflowAgents(unittest.TestCase):
    def setUp(self):
        sid = str(uuid.uuid4()); self.f = server.PROJ / "-root" / f"{sid}.jsonl"; self.f.parent.mkdir(parents=True, exist_ok=True)
        self.f.write_text(json.dumps({"type": "user", "toolUseResult": {"status": "async_launched", "workflowName": "build-it", "runId": "wf_1234abcd-5ef"}}) + "\n")
        self.sub = self.f.parent / sid / "subagents"; w = self.sub / "workflows" / "wf_1234abcd-5ef"; w.mkdir(parents=True)
        for aid, desc, ts in (("aaa111", "Gate check", "2026-12-17T10:00:00Z"), ("bbb222", "Reconcile plan", "2026-12-17T10:05:00Z")):
            (w / f"agent-{aid}.meta.json").write_text(json.dumps({"agentType": "workflow-subagent", "description": desc, "workflowPhase": desc.split()[0]}))
            (w / f"agent-{aid}.jsonl").write_text(reply(ts, 2))
        (w / "journal.jsonl").write_text("".join(json.dumps(o) + "\n" for o in (
            {"type": "launched"}, {"type": "started", "agentId": "aaa111"}, {"type": "result", "agentId": "aaa111"}, {"type": "started", "agentId": "bbb222"})))
        (self.sub / "agent-ccc333.meta.json").write_text(json.dumps({"description": "Plain agent", "finished": True}))  # an Agent tool subagent beside them
        (self.sub / "agent-ccc333.jsonl").write_text(reply("2026-12-17T09:00:00Z"))

    def test_grouped_under_their_run(self):
        by = {a["id"]: a for a in server.agents(self.f)}
        g = by["wf_1234abcd-5ef"]
        self.assertEqual((g["desc"], g["group"], g["parent"], g["running"], g["tools"]), ("Workflow: build-it", 1, None, True, 4))
        self.assertEqual((g["first"], g["last"]), ("2026-12-17T10:00:00Z", "2026-12-17T10:05:00Z"))
        self.assertEqual({k: (by[k]["parent"], by[k]["running"], by[k]["phase"], by[k]["wf"]) for k in ("aaa111", "bbb222")},
                         {"aaa111": ("wf_1234abcd-5ef", False, "Gate", 1), "bbb222": ("wf_1234abcd-5ef", True, "Reconcile", 1)})  # the journal has a result for aaa111 only
        self.assertEqual((by["ccc333"]["parent"], by["ccc333"]["running"]), (None, False))

    def test_stale_agent_not_running(self):  # a run that died with an agent "started": no writes for 10 minutes means it's gone
        j = self.sub / "workflows" / "wf_1234abcd-5ef" / "agent-bbb222.jsonl"; os.utime(j, (time.time() - 700,) * 2)
        by = {a["id"]: a for a in server.agents(self.f)}
        self.assertFalse(by["bbb222"]["running"]); self.assertFalse(by["wf_1234abcd-5ef"]["running"])

    def test_transcript_and_counts(self):
        self.assertEqual(server.agent_file(self.f, "bbb222"), self.sub / "workflows" / "wf_1234abcd-5ef" / "agent-bbb222.jsonl")
        self.assertEqual(server.agent_file(self.f, "ccc333"), self.sub / "agent-ccc333.jsonl")
        self.assertEqual(server.info(self.f)["subagents"], 3)

    def test_name_falls_back_to_run_id(self):
        self.f.write_text(""); server._wfn.clear()  # names are kept once found
        self.assertIn("Workflow: wf_1234abcd-5ef", [a["desc"] for a in server.agents(self.f)])

if __name__ == "__main__": unittest.main()
