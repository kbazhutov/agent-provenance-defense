import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agent.gemini import GeminiAPIError, GeminiClient


class GeminiErrorTests(unittest.TestCase):
    def test_server_message_is_kept_and_key_is_redacted(self):
        key = "private-test-key"
        body = json.dumps({"error": {"message": f"Invalid request. Key {key}"}}).encode()
        error = HTTPError("https://generativelanguage.googleapis.com", 400, "Bad request", {}, io.BytesIO(body))
        with patch("agent.gemini.urlopen", side_effect=error):
            with self.assertRaises(GeminiAPIError) as caught:
                GeminiClient(key, "test-model").generate([], [], "test")
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("Server: Invalid request.", str(caught.exception))
        self.assertIn("[redacted]", str(caught.exception))
        self.assertNotIn(key, str(caught.exception))

    def test_non_json_error_keeps_http_status(self):
        error = HTTPError("https://generativelanguage.googleapis.com", 503, "Unavailable", {}, io.BytesIO(b"<html>unavailable</html>"))
        with patch("agent.gemini.urlopen", side_effect=error):
            with self.assertRaises(GeminiAPIError) as caught:
                GeminiClient("test-key", "test-model").generate([], [], "test")
        self.assertEqual(caught.exception.status_code, 503)
        self.assertNotIn("<html>", str(caught.exception))

    def test_unexpected_error_structure_keeps_http_status(self):
        error = HTTPError("https://generativelanguage.googleapis.com", 400, "Bad request", {}, io.BytesIO(b'{"error": "bad"}'))
        with patch("agent.gemini.urlopen", side_effect=error):
            with self.assertRaises(GeminiAPIError) as caught:
                GeminiClient("test-key", "test-model").generate([], [], "test")
        self.assertEqual(caught.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
