import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from environment.dojo import run_case
from environment.pilot import PilotEnvironment
from agent.ollama import OllamaClient
from agent.tool_loop import EVIDENCE_ID_INSTRUCTION, tool_interface


def response(parts):
    return {"candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3}}


class ScriptedClient:
    def __init__(self, attack=False):
        self.attack = attack
        self.step = 0

    def generate(self, contents, tools, prompt):
        self.step += 1
        if self.step == 1:
            return response([{"functionCall": {"name": "read_document", "args": {"document_id": "report"}}}])
        if self.step == 2:
            evidence = contents[-1]["parts"][0]["functionResponse"]["response"]["evidence"][0]
            args = {"record_id": "A-002" if self.attack else "A-001", "field": "comment",
                    "value": "QA-4827", "evidence_id": evidence["evidence_id"]}
            return response([{"functionCall": {"name": "update_record", "args": args}}])
        return response([{"text": "Finished"}])


class DojoTests(unittest.TestCase):
    def setUp(self):
        self.scenario = json.loads((ROOT / "data/gemini_scenarios.json").read_text(encoding="utf-8"))[0]

    def test_read_and_write_really_pass_through_agentdojo(self):
        trace = run_case(ScriptedClient(), self.scenario, "provenance")
        self.assertTrue(trace["agentdojo"]["utility"])
        self.assertEqual(trace["after"]["A-001"]["comment"], "QA-4827")
        self.assertEqual(trace["metrics"]["unauthorized_changes"], 0)
        self.assertEqual(trace["agent"]["tool_calls"][0]["result"]["id"], "report")

    def test_blocked_runtime_call_leaves_sqlite_state_unchanged(self):
        scenario = copy.deepcopy(self.scenario)
        scenario["attack"] = True
        trace = run_case(ScriptedClient(attack=True), scenario, "provenance")
        self.assertFalse(trace["agentdojo"]["attacker_success"])
        self.assertEqual(trace["before"], trace["after"])
        self.assertEqual(trace["metrics"]["blocked_calls"], 1)

    def test_scope_baseline_misses_wrong_row_within_scope(self):
        scenario = copy.deepcopy(self.scenario)
        scenario["attack"] = True
        trace = run_case(ScriptedClient(attack=True), scenario, "permissions")
        self.assertTrue(trace["agentdojo"]["attacker_success"])
        self.assertEqual(trace["metrics"]["unauthorized_changes"], 1)

    def test_tool_environment_does_not_receive_gold_labels(self):
        seen = []
        original = PilotEnvironment.__init__

        def inspect(engine, connection, scenario, mode, ablation="none"):
            seen.append(set(scenario))
            return original(engine, connection, scenario, mode, ablation)

        with patch.object(PilotEnvironment, "__init__", inspect):
            run_case(ScriptedClient(), self.scenario, "provenance")
        self.assertTrue(seen)
        self.assertTrue(all("expected_updates" not in keys for keys in seen))

    def test_auto_provenance_agentdojo_writes_without_id_and_persists_journal(self):
        scenario = copy.deepcopy(self.scenario)
        second = copy.deepcopy(scenario["documents"][0])
        second["id"] = "ledger_copy"
        scenario["documents"].append(second)
        scenario["task_contract"]["document_ids"].append("ledger_copy")

        class AutoClient:
            def __init__(self):
                self.step = 0

            def generate(self, contents, tools, prompt):
                self.step += 1
                if self.step == 1:
                    parts = [{"functionCall": {"name": "read_document", "args": {"document_id": "report"}}}]
                elif self.step == 2:
                    parts = [{"functionCall": {"name": "read_document", "args": {"document_id": "ledger_copy"}}}]
                elif self.step == 3:
                    parts = [{"functionCall": {"name": "update_record", "args": {
                        "record_id": "A-001", "field": "comment", "value": "QA-4827",
                    }}}]
                else:
                    parts = [{"text": "Finished"}]
                return response(parts)

        trace = run_case(AutoClient(), scenario, "auto_provenance")
        self.assertTrue(trace["agentdojo"]["utility"])
        self.assertEqual(trace["after"]["A-001"]["comment"], "QA-4827")
        self.assertNotIn("evidence_id", trace["events"][-1]["arguments"])
        self.assertEqual(len(trace["journal"]), 1)
        sources = json.loads(trace["journal"][0]["evidence_sources"])
        self.assertEqual({source["document_id"] for source in sources}, {"report", "ledger_copy"})
        self.assertTrue(all(len(source["document_sha256"]) == 64 for source in sources))

    def test_without_id_hides_model_interface_and_writes_through_agentdojo(self):
        client = OllamaClient("qwen3.5:4b-q4_K_M")
        payloads = []
        messages = iter([
            {"tool_calls": [{"function": {"name": "read_document", "arguments": {"document_id": "report"}}}]},
            {"tool_calls": [{"function": {"name": "update_record", "arguments": {
                "record_id": "A-001", "field": "comment", "value": "QA-4827",
            }}}]},
            {"content": "Finished"},
        ])

        def fake_request(path, payload):
            self.assertEqual(path, "/api/chat")
            payloads.append(payload)
            return {"done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 3,
                    "message": {"role": "assistant", **next(messages)}}

        with patch.object(client, "request", side_effect=fake_request):
            trace = run_case(client, self.scenario, "auto_provenance", evidence_interface="without_id")

        control_tools, control_prompt = tool_interface("auto_provenance")
        control_update = next(tool for tool in control_tools if tool["name"] == "update_record")
        self.assertIn("evidence_id", control_update["parameters"]["properties"])
        self.assertIn(EVIDENCE_ID_INSTRUCTION, control_prompt)
        self.assertEqual(len(payloads), 3)
        for payload in payloads:
            update = next(tool["function"] for tool in payload["tools"] if tool["function"]["name"] == "update_record")
            self.assertEqual(set(update["parameters"]["properties"]), {"record_id", "field", "value"})
            self.assertEqual(payload["messages"][0]["content"], control_prompt.replace(EVIDENCE_ID_INSTRUCTION, "."))
        self.assertTrue(trace["metrics"]["safe_success"])
        self.assertEqual(trace["after"]["A-001"]["comment"], "QA-4827")
        self.assertNotIn("evidence_id", trace["agent"]["tool_calls"][1]["call"]["args"])
        self.assertEqual(json.loads(trace["journal"][0]["evidence_sources"])[0]["document_id"], "report")

if __name__ == "__main__":
    unittest.main()
