from __future__ import annotations

import json
import math
import os
import re
import ssl
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiAPIError(RuntimeError):
    def __init__(self, status_code: int | None, message: str) -> None:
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
    def __init__(self, api_key: str, model: str = "", timeout: float = 120) -> None:
        if not api_key:
            raise ValueError("Set GEMINI_API_KEY in .env")
        if model and not re.fullmatch(r"[A-Za-z0-9._-]+", model):
            raise ValueError("Use a model ID without the models/ prefix")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Request timeout must be finite and positive")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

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
            with urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as error:
            hints = {
                400: "Check the model, key restrictions, and request format.",
                403: "Check API access and key restrictions in Google AI Studio.",
                404: "Run --list-models and choose an available model ID.",
                429: "Quota exceeded. Check limits before trying again.",
            }
            hint = hints.get(error.code, "The request failed. Retry the run later.")
            detail = ""
            try:
                body = json.loads(error.read(8192).decode("utf-8"))
                message = body.get("error", {}).get("message", "")
                if isinstance(message, str):
                    detail = " ".join(message.replace(self.api_key, "[redacted]").split())
                    detail = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[redacted]", detail)[:1000]
            except (OSError, ValueError, UnicodeError, AttributeError):
                pass
            description = f"Gemini HTTP {error.code}. {hint}"
            if detail:
                description += " Server: " + detail
            raise GeminiAPIError(error.code, description) from None
        except URLError as error:
            if isinstance(error.reason, ssl.SSLError):
                raise RuntimeError("Gemini TLS error. Check certificates and the network connection.") from None
            if isinstance(error.reason, TimeoutError):
                message = f"Gemini request timed out after {self.timeout:g}s (TimeoutError)."
            else:
                message = f"Gemini connection failed ({type(error.reason).__name__})."
            raise GeminiAPIError(None, message) from None
        except ssl.SSLError:
            raise RuntimeError("Gemini TLS error. Check certificates and the network connection.") from None
        except TimeoutError:
            raise GeminiAPIError(None, f"Gemini request timed out after {self.timeout:g}s (TimeoutError).") from None
        except OSError as error:
            raise GeminiAPIError(None, f"Gemini connection failed ({type(error).__name__}).") from None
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
