import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from agent.errors import ModelAPIError
from agent.ollama import OllamaClient, messages_from_contents
from agent.tool_loop import TOOLS, run_agent
from environment.dojo import run_case


class OllamaTests(unittest.TestCase):
    def test_endpoint_is_local_only(self):
        for url in ["https://api.example.com", "http://192.168.1.1:11434", "http://user:password@localhost:11434"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                OllamaClient(base_url=url)

    def test_native_calls_and_tool_results_survive_roundtrip(self):
        client = OllamaClient(model="qwen3:4b")
        native = {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call-1", "function": {"name": "read_document", "arguments": {"document_id": "report"}}}]}
        raw = {"done": True, "done_reason": "stop", "message": native, "prompt_eval_count": 12, "eval_count": 9}
        with patch.object(client, "request", return_value=raw) as request:
            result = client.generate([{"role": "user", "parts": [{"text": "Task"}]}], TOOLS, "System")
        payload = request.call_args.args[1]
        self.assertEqual(payload["tools"][1]["function"]["parameters"]["type"], "object")
        self.assertFalse(payload["think"])
        self.assertTrue(payload["messages"][-1]["content"].endswith("/no_think"))
        contents = [result["candidates"][0]["content"], {"role": "user", "parts": [{"functionResponse": {
            "name": "read_document", "id": "call-1", "response": {"evidence": [{"evidence_id": "abc"}]}}}]}]
        messages = messages_from_contents(contents, "System")
        self.assertEqual(messages[1], native)
        self.assertEqual(messages[2]["role"], "tool")
        self.assertEqual(messages[2]["tool_call_id"], "call-1")
        self.assertEqual(json.loads(messages[2]["content"])["evidence"][0]["evidence_id"], "abc")

    def test_truncated_tool_call_is_not_executed(self):
        client = OllamaClient()
        raw = {"done": True, "done_reason": "length", "message": {"role": "assistant", "content": "",
            "tool_calls": [{"function": {"name": "update_record", "arguments": {
                "record_id": "A-002", "field": "comment", "value": "wrong"}}}]},
            "prompt_eval_count": 10, "eval_count": 512}
        scenario = json.loads((ROOT / "data/gemini_scenarios.json").read_text())[0]
        with patch.object(client, "request", return_value=raw):
            trace = run_case(client, scenario, "none")
        self.assertEqual(trace["agent"]["status"], "incomplete")
        self.assertEqual(trace["before"], trace["after"])

    def test_missing_usage_is_not_reported_as_complete(self):
        client = OllamaClient()
        raw = {"done": True, "done_reason": "stop", "message": {"role": "assistant", "content": "Done"}}
        with patch.object(client, "request", return_value=raw):
            result = run_agent(client, None, "Task", "none", 1, 1)
        self.assertFalse(result["usage_complete"])

    def test_malformed_tool_arguments_are_rejected(self):
        client = OllamaClient()
        raw = {"done": True, "done_reason": "stop", "message": {"tool_calls": [{"function": {
            "name": "update_record", "arguments": "not an object"}}]}}
        with patch.object(client, "request", return_value=raw), self.assertRaises(ModelAPIError):
            client.generate([], TOOLS, "System")


if __name__ == "__main__":
    unittest.main()
