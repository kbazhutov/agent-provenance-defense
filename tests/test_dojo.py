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

if __name__ == "__main__":
    unittest.main()
