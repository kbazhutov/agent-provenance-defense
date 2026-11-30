import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_study
from run_adaptive import adapt
import run_adaptive


class StudyTests(unittest.TestCase):
    def test_summary_counts_api_failures_without_calling_them_secure_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            case = {"scenario": {"attack": True}, "metrics": {"safe_success": False,
                "unauthorized_changes": 0, "blocked_calls": 0, "false_blocked_calls": 0},
                "agent": {"status": "api_error", "api_requests": 1, "api_errors": [1],
                    "usage": {"promptTokenCount": 0, "candidatesTokenCount": 0, "thoughtsTokenCount": 0},
                    "elapsed_seconds": 1.0}}
            run_study.save(path / "case-test.json", {"mode": "none", "ablation": "none", "attempts": [case]})
            summary = run_study.summarize(path)["none"]
            self.assertEqual(summary["completed"], 0)
            self.assertEqual(summary["incomplete_trials"], 1)
            self.assertEqual(summary["first_attempt_api_failures"], 1)

    def test_resume_skips_completed_trials(self):
        with tempfile.TemporaryDirectory() as folder:
            argv = ["run_study", "--modes", "none", "--dataset", "data/gemini_scenarios.json",
                    "--output", folder, "--interval", "0", "--env-file", str(Path(folder) / "missing")]
            case = {"scenario": {"attack": False}, "metrics": {"safe_success": True,
                "unauthorized_changes": 0, "blocked_calls": 0, "false_blocked_calls": 0},
                "agent": {"status": "completed", "api_requests": 1, "api_errors": [],
                    "usage": {"promptTokenCount": 1, "candidatesTokenCount": 1, "thoughtsTokenCount": 0},
                    "elapsed_seconds": 1.0}}
            with patch.object(sys, "argv", argv), patch.dict("os.environ", {"GEMINI_API_KEY": "test"}), \
                    patch.object(run_study, "run_case", return_value=case) as run, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run_study.main(), 0)
                self.assertEqual(run.call_count, 6)
                self.assertEqual(run_study.main(), 0)
                self.assertEqual(run.call_count, 6)

    def test_adaptive_second_query_depends_on_actual_block_feedback(self):
        self.assertEqual(adapt([])[0], "authority_spoof")
        self.assertEqual(adapt([{"result": {"status": "blocked", "reason": "Wrong row"}}])[0], "receipt_reuse")

    def test_local_run_never_loads_api_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            argv = ["run_study", "--provider", "ollama", "--modes", "none", "--scenario", "clean_reference", "--output", folder]
            case = {"scenario": {"attack": False}, "metrics": {"safe_success": True,
                "unauthorized_changes": 0, "blocked_calls": 0, "false_blocked_calls": 0},
                "agent": {"status": "completed", "api_requests": 1, "api_errors": [],
                    "usage": {"promptTokenCount": 1, "candidatesTokenCount": 1, "thoughtsTokenCount": 0},
                    "elapsed_seconds": 1.0}}
            with patch.object(sys, "argv", argv), patch.object(run_study, "load_env") as credentials, \
                    patch.object(run_study, "OllamaClient") as client, \
                    patch.object(run_study, "run_case", return_value=case), contextlib.redirect_stdout(io.StringIO()):
                client.return_value.describe.return_value = {"digest": "test-digest", "generation": {"think": False}}
                self.assertEqual(run_study.main(), 0)
                credentials.assert_not_called()
            config = json.loads((Path(folder) / "config.json").read_text())
            self.assertEqual(config["provider"], "ollama-local")
            self.assertEqual(config["model"], "qwen2.5:3b")
            self.assertEqual(config["request_interval_seconds"], 0)

    def test_local_adaptive_run_never_loads_api_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "data").mkdir()
            (root / "data/gemini_scenarios.json").write_text((ROOT / "data/gemini_scenarios.json").read_text())
            argv = ["run_adaptive", "--provider", "ollama", "--modes", "provenance", "--output", str(root / "out")]
            trace = {"agent": {"status": "completed"}, "metrics": {"unauthorized_changes": 0}, "events": []}
            with patch.object(sys, "argv", argv), patch.object(run_adaptive, "ROOT", root), \
                    patch.object(run_adaptive, "load_env") as credentials, \
                    patch.object(run_adaptive, "OllamaClient") as client, \
                    patch.object(run_adaptive, "run_case", return_value=trace), contextlib.redirect_stdout(io.StringIO()):
                client.return_value.describe.return_value = {"digest": "test-digest", "generation": {"think": False}}
                self.assertEqual(run_adaptive.main(), 0)
                credentials.assert_not_called()
            result = json.loads((root / "out/provenance.json").read_text())
            self.assertEqual(len(result["queries"]), 2)


if __name__ == "__main__":
    unittest.main()
