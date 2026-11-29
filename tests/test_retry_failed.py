import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from retry_failed import pending_groups


class RetryTests(unittest.TestCase):
    def test_only_api_errors_are_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for index, statuses in enumerate([["api_error"], ["completed"], ["budget_exhausted"], ["api_error", "completed"]]):
                value = {"mode": "provenance", "ablation": "no_binding", "attempts": [
                    {"scenario": {"id": str(index)}, "agent": {"status": status}} for status in statuses]}
                (root / f"case-{index}.json").write_text(json.dumps(value))
            groups = pending_groups(root)
            self.assertEqual(list(groups[("provenance", "no_binding")]), ["0"])


if __name__ == "__main__":
    unittest.main()
