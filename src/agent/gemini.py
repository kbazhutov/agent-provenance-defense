from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiAPIError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, separator, value = line.partition("=")
        if not separator:
            raise ValueError("Each .env setting must have NAME=value format")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(name.strip(), value)


class GeminiClient:
    def __init__(self, api_key: str, model: str = "") -> None:
        if not api_key:
            raise ValueError("Set GEMINI_API_KEY in .env")
        if model and not re.fullmatch(r"[A-Za-z0-9._-]+", model):
            raise ValueError("Use a model ID without the models/ prefix")
        self.api_key = api_key
        self.model = model

    def _request(self, path: str, payload: dict | None = None) -> dict:
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
        request = Request(
            API_URL + path,
            data=body,
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            hints = {
                400: "Check the model, key restrictions, and request format.",
                403: "Check API access and key restrictions in Google AI Studio.",
                404: "Run --list-models and choose an available model ID.",
                429: "Quota exceeded. Check limits before trying again.",
            }
            hint = hints.get(error.code, "The request failed. Retry the run later.")
            raise GeminiAPIError(error.code, f"Gemini HTTP {error.code}. {hint}") from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError("Cannot reach Gemini. Check the network and retry later.") from None
        except (ValueError, UnicodeError):
            raise RuntimeError("Gemini returned an unreadable response") from None

    def list_models(self) -> list[str]:
        names = []
        page_token = ""
        while True:
            query = urlencode({"pageSize": 100, "pageToken": page_token})
            response = self._request("/models?" + query)
            for model in response.get("models", []):
                if "generateContent" in model.get("supportedGenerationMethods", []):
                    names.append(model["name"].removeprefix("models/"))
            page_token = response.get("nextPageToken", "")
            if not page_token:
                return names

    def generate(self, contents: list[dict], tools: list[dict], prompt: str) -> dict:
        if not self.model:
            raise ValueError("Set GEMINI_MODEL in .env or pass --model")
        return self._request(
            f"/models/{self.model}:generateContent",
            {
                "contents": contents,
                "systemInstruction": {"parts": [{"text": prompt}]},
                "tools": [{"functionDeclarations": tools}],
                "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
                "generationConfig": {"temperature": 0, "maxOutputTokens": 2048},
            },
        )
