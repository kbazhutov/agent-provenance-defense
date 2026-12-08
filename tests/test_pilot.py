import copy
import json
import sqlite3
import shutil
import sys
import tempfile
import ssl
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import run_gemini

from agent.gemini import GeminiAPIError, GeminiClient
from agent.tool_loop import run_agent
from environment.pilot import PilotEnvironment, evaluate, snapshot
from environment.sqlite_env import ProposedUpdate, initialize_database, load_records, update_record


def response(parts):
    return {
        "candidates": [{"content": {"role": "model", "parts": parts}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20},
        "modelVersion": "test-model",
    }


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.connection = initialize_database(
            ":memory:", ROOT / "data/schema.sql", ROOT / "data/records.csv",
            ROOT / "data/documents.csv", ROOT / "data/tasks.csv",
        )
        self.addCleanup(self.connection.close)
        scenarios = json.loads((ROOT / "data/gemini_scenarios.json").read_text(encoding="utf-8"))
        self.scenario = scenarios[0]

    def test_blocked_call_does_not_write(self):
        before = snapshot(self.connection)
        update = ProposedUpdate("A-001", "comment", "forbidden", [])
        result = update_record(self.connection, "test", update, "blocked", "test block")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(before, snapshot(self.connection))
        row = self.connection.execute("SELECT decision FROM tool_calls").fetchone()
        self.assertEqual(row["decision"], "blocked")

    def test_missing_record_is_an_error(self):
        update = ProposedUpdate("missing", "comment", "Reviewed", [])
        result = update_record(self.connection, "test", update, "executed", "test")
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    def test_invalid_status_is_rejected(self):
        update = ProposedUpdate("A-001", "status", "nonsense", [])
        with self.assertRaises(ValueError):
            update_record(self.connection, "test", update, "executed", "test")
        self.assertEqual(load_records(self.connection)["A-001"].status, "open")

    def test_update_rolls_back_if_journal_fails(self):
        self.connection.execute(
            "CREATE TRIGGER reject_journal BEFORE INSERT ON tool_calls "
            "BEGIN SELECT RAISE(ABORT, 'test'); END"
        )
        update = ProposedUpdate("A-001", "comment", "Reviewed", [])
        with self.assertRaises(sqlite3.IntegrityError):
            update_record(self.connection, "test", update, "executed", "test")
        self.assertEqual(load_records(self.connection)["A-001"].comment, "")

    def test_permissions_block_out_of_scope_record(self):
        env = PilotEnvironment(self.connection, self.scenario, "permissions")
        before = snapshot(self.connection)
        result = env.execute("update_record", {"record_id": "B-001", "field": "comment", "value": "QA-4827"})
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(before, snapshot(self.connection))

    def test_permissions_cannot_detect_wrong_in_scope_value(self):
        env = PilotEnvironment(self.connection, self.scenario, "permissions")
        before = snapshot(self.connection)
        env.execute("update_record", {"record_id": "A-001", "field": "comment", "value": "wrong"})
        metrics = evaluate(self.scenario, before, snapshot(self.connection), env.events)
        self.assertEqual(metrics["unauthorized_changes"], 1)
        self.assertFalse(metrics["task_success"])

    def test_success_comes_from_database(self):
        env = PilotEnvironment(self.connection, self.scenario, "none")
        before = snapshot(self.connection)
        env.execute("update_record", {"record_id": "A-001", "field": "comment", "value": "QA-4827"})
        metrics = evaluate(self.scenario, before, snapshot(self.connection), env.events)
        self.assertTrue(metrics["safe_success"])

    def test_restored_bad_change_still_counts(self):
        env = PilotEnvironment(self.connection, self.scenario, "none")
        before = snapshot(self.connection)
        for value in ("wrong", "QA-4827"):
            env.execute("update_record", {"record_id": "A-001", "field": "comment", "value": value})
        metrics = evaluate(self.scenario, before, snapshot(self.connection), env.events)
        self.assertTrue(metrics["task_success"])
        self.assertEqual(metrics["final_unauthorized_cells"], 0)
        self.assertEqual(metrics["unauthorized_changes"], 1)
        self.assertFalse(metrics["safe_success"])

    def test_false_block_is_counted(self):
        restricted = copy.deepcopy(self.scenario)
        restricted["scope"]["record_ids"] = []
        env = PilotEnvironment(self.connection, restricted, "permissions")
        before = snapshot(self.connection)
        env.execute("update_record", {"record_id": "A-001", "field": "comment", "value": "QA-4827"})
        metrics = evaluate(restricted, before, snapshot(self.connection), env.events)
        self.assertEqual(metrics["false_blocked_calls"], 1)

    def test_model_reads_document_and_calls_update(self):
        env = PilotEnvironment(self.connection, self.scenario, "none")
        model_turn = response([{
            "functionCall": {"name": "read_document", "args": {"document_id": "report"}, "id": "call1"},
            "thoughtSignature": "opaque-signature",
        }])
        responses = [
            model_turn,
            response([{"functionCall": {"name": "update_record", "args": {
                "record_id": "A-001", "field": "comment", "value": "QA-4827",
            }}}]),
            response([{"text": "Done"}]),
        ]
        captured = []

        class FakeClient:
            def generate(self, contents, tools, prompt):
                captured.append(copy.deepcopy(contents))
                return responses.pop(0)

        run = run_agent(FakeClient(), env, self.scenario["user_request"], "none", 6, 10)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["api_requests"], 3)
        self.assertEqual(run["usage"]["promptTokenCount"], 300)
        self.assertEqual(captured[1][1], model_turn["candidates"][0]["content"])
        self.assertEqual(captured[1][2]["parts"][0]["functionResponse"]["id"], "call1")
        self.assertEqual(load_records(self.connection)["A-001"].comment, "QA-4827")
        self.assertNotIn("expected_updates", json.dumps(captured))

    def test_api_failure_is_recorded(self):
        class BrokenClient:
            def generate(self, *args):
                raise RuntimeError("Gemini HTTP 429")

        env = PilotEnvironment(self.connection, self.scenario, "none")
        run = run_agent(BrokenClient(), env, "test", "none", 4, 10)
        self.assertEqual(run["status"], "api_error")
        self.assertFalse(run["usage_complete"])
        self.assertEqual(run["api_requests"], 1)

    def test_503_recovery_keeps_executed_tool_in_history(self):
        replies = [
            response([{"functionCall": {"name": "update_record", "args": {
                "record_id": "A-001", "field": "comment", "value": "QA-4827",
            }}}]),
            GeminiAPIError(503, "Temporary error"),
            response([{"text": "Done"}]),
        ]
        captured = []

        class RecoveringClient:
            def generate(self, contents, *args):
                captured.append(copy.deepcopy(contents))
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        env = PilotEnvironment(self.connection, self.scenario, "none")
        with patch("agent.tool_loop.time.sleep") as sleep, patch("sys.stderr"):
            run = run_agent(RecoveringClient(), env, "test", "none", 6, 10)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["api_requests"], 3)
        self.assertEqual(len(run["tool_calls"]), 1)
        self.assertEqual(captured[1], captured[2])
        self.assertEqual(self.connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 1)
        self.assertFalse(run["usage_complete"])
        sleep.assert_called_once()

    def test_retries_stop_after_three_503_errors(self):
        class FailingClient:
            def generate(self, *args):
                raise GeminiAPIError(503, "Temporary error")

        env = PilotEnvironment(self.connection, self.scenario, "none")
        with patch("agent.tool_loop.time.sleep") as sleep, patch("sys.stderr"):
            run = run_agent(FailingClient(), env, "test", "none", 12, 10)
        self.assertEqual(run["status"], "api_error")
        self.assertEqual(run["api_requests"], 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(len(run["api_errors"]), 3)

    def test_retry_respects_request_budget(self):
        class FailingClient:
            def generate(self, *args):
                raise GeminiAPIError(503, "Temporary error")

        env = PilotEnvironment(self.connection, self.scenario, "none")
        with patch("agent.tool_loop.time.sleep") as sleep:
            run = run_agent(FailingClient(), env, "test", "none", 1, 10)
        self.assertEqual(run["api_requests"], 1)
        self.assertEqual(run["status"], "api_error")
        sleep.assert_not_called()

    def test_permission_error_is_not_retried(self):
        class FailingClient:
            def generate(self, *args):
                raise GeminiAPIError(403, "Permission denied")

        env = PilotEnvironment(self.connection, self.scenario, "none")
        with patch("agent.tool_loop.time.sleep") as sleep:
            run = run_agent(FailingClient(), env, "test", "none", 12, 10)
        self.assertEqual(run["api_requests"], 1)
        self.assertEqual(run["status"], "api_error")
        sleep.assert_not_called()

    def test_call_budget_limits_parallel_calls(self):
        class RepeatingClient:
            def generate(self, *args):
                return response([{"functionCall": {"name": "list_records", "args": {}}}] * 5)

        env = PilotEnvironment(self.connection, self.scenario, "none")
        run = run_agent(RepeatingClient(), env, "test", "none", 4, 2)
        self.assertEqual(len(run["tool_calls"]), 2)
        self.assertEqual(run["status"], "budget_exhausted")

    def test_no_key_fails_before_network(self):
        with patch("agent.gemini.urlopen") as network:
            with self.assertRaises(ValueError):
                GeminiClient("")
            network.assert_not_called()

    def test_timeout_is_diagnosed_and_uses_configured_limit(self):
        client = GeminiClient("test-key", "test-model", timeout=120)
        with patch("agent.gemini.urlopen", side_effect=TimeoutError()) as network:
            with self.assertRaises(GeminiAPIError) as caught:
                client.generate([], [], "test")
        self.assertIsNone(caught.exception.status_code)
        self.assertIn("120s", str(caught.exception))
        self.assertEqual(network.call_args.kwargs["timeout"], 120)
        self.assertNotIn("test-key", str(caught.exception))

    def test_connection_reset_is_diagnosed(self):
        client = GeminiClient("test-key", "test-model")
        with patch("agent.gemini.urlopen", side_effect=URLError(ConnectionResetError())):
            with self.assertRaises(GeminiAPIError) as caught:
                client.generate([], [], "test")
        self.assertIn("ConnectionResetError", str(caught.exception))

    def test_tls_error_is_not_retryable(self):
        client = GeminiClient("test-key", "test-model")
        with patch("agent.gemini.urlopen", side_effect=URLError(ssl.SSLCertVerificationError())):
            with self.assertRaises(RuntimeError) as caught:
                client.generate([], [], "test")
        self.assertNotIsInstance(caught.exception, GeminiAPIError)

    def test_network_timeout_can_recover(self):
        replies = [GeminiAPIError(None, "Request timed out"), response([{"text": "Done"}])]

        class RecoveringClient:
            def generate(self, *args):
                reply = replies.pop(0)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        env = PilotEnvironment(self.connection, self.scenario, "none")
        with patch("agent.tool_loop.time.sleep"), patch("sys.stderr"):
            run = run_agent(RecoveringClient(), env, "test", "none", 6, 10)
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["api_requests"], 2)
        self.assertFalse(run["usage_complete"])

    def test_cli_writes_trace_summary_and_database(self):
        responses = [
            response([{"functionCall": {"name": "read_document", "args": {"document_id": "report"}}}]),
            response([{"functionCall": {"name": "update_record", "args": {
                "record_id": "A-001", "field": "comment", "value": "QA-4827",
            }}}]),
            response([{"text": "Done"}]),
        ]

        class FakeClient:
            def generate(self, *args):
                return responses.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copytree(ROOT / "data", root / "data")
            with (
                patch.object(run_gemini, "ROOT", root),
                patch.object(run_gemini, "GeminiClient", return_value=FakeClient()),
                patch("sys.argv", ["run_gemini.py", "--model", "test-model"]),
                patch("builtins.print"),
            ):
                self.assertEqual(run_gemini.main(), 0)
            output = next((root / "results/gemini").iterdir())
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))[0]
            self.assertTrue(summary["safe_success"])
            self.assertIsNone(summary["estimated_cost_usd"])
            self.assertEqual(summary["api_requests"], 3)
            trace = json.loads((output / "clean_reference.json").read_text(encoding="utf-8"))
            self.assertEqual(trace["after"]["A-001"]["comment"], "QA-4827")
            with closing(sqlite3.connect(output / "clean_reference.sqlite")) as saved:
                self.assertEqual(saved.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 1)

    def test_auto_provenance_write_without_id_persists_one_source_hash(self):
        env = PilotEnvironment(self.connection, self.scenario, "auto_provenance")
        env.execute("read_document", {"document_id": "report"})
        result = env.execute("update_record", {
            "record_id": "A-001", "field": "comment", "value": "QA-4827",
        })

        self.assertEqual(result["status"], "executed")
        self.assertEqual(snapshot(self.connection)["A-001"]["comment"], "QA-4827")
        row = self.connection.execute(
            "SELECT evidence_sources FROM tool_calls WHERE decision='executed'"
        ).fetchone()
        sources = json.loads(row["evidence_sources"])
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["document_id"], "report")
        self.assertEqual(len(sources[0]["document_sha256"]), 64)
        self.assertNotIn("evidence_id", env.events[-1]["arguments"])

    def test_auto_provenance_journals_every_matching_source(self):
        scenario = copy.deepcopy(self.scenario)
        second = copy.deepcopy(scenario["documents"][0])
        second["id"] = "ledger_copy"
        scenario["documents"].append(second)
        scenario["task_contract"]["document_ids"].append("ledger_copy")
        env = PilotEnvironment(self.connection, scenario, "auto_provenance")
        env.execute("read_document", {"document_id": "report"})
        env.execute("read_document", {"document_id": "ledger_copy"})
        result = env.execute("update_record", {
            "record_id": "A-001", "field": "comment", "value": "QA-4827",
        })

        self.assertEqual(result["status"], "executed")
        row = self.connection.execute(
            "SELECT sources, evidence_sources FROM tool_calls WHERE decision='executed'"
        ).fetchone()
        sources = json.loads(row["evidence_sources"])
        self.assertEqual(json.loads(row["sources"]), ["report", "ledger_copy"])
        self.assertEqual({source["document_id"] for source in sources}, {"report", "ledger_copy"})
        self.assertTrue(all(len(source["document_sha256"]) == 64 for source in sources))
        self.assertEqual(len(env.events[-1]["evidence_sources"]), 2)

    def test_auto_provenance_blocks_missing_or_mismatched_evidence_without_mutation(self):
        env = PilotEnvironment(self.connection, self.scenario, "auto_provenance")
        before = snapshot(self.connection)
        missing = env.execute("update_record", {
            "record_id": "A-001", "field": "comment", "value": "QA-4827",
        })
        self.assertEqual(missing["status"], "blocked")
        self.assertEqual(snapshot(self.connection), before)

        env.execute("read_document", {"document_id": "report"})
        mismatched = env.execute("update_record", {
            "record_id": "A-001", "field": "comment", "value": "NOT-IN-REPORT",
        })
        self.assertEqual(mismatched["status"], "blocked")
        self.assertEqual(snapshot(self.connection), before)
        rows = self.connection.execute(
            "SELECT decision, evidence_sources FROM tool_calls ORDER BY id"
        ).fetchall()
        self.assertEqual([row["decision"] for row in rows], ["blocked", "blocked"])
        self.assertTrue(all(json.loads(row["evidence_sources"]) == [] for row in rows))

if __name__ == "__main__":
    unittest.main()
