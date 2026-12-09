"""Local Ollama transport for the shared tool loop. No cloud credentials."""

import hashlib
import json
import math
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from agent.errors import ModelAPIError


def json_schema(value):
    if isinstance(value, list):
        return [json_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: item.lower() if key == "type" and isinstance(item, str) else json_schema(item)
            for key, item in value.items()}


def ollama_tools(tools):
    return [{"type": "function", "function": {**tool, "parameters": json_schema(tool["parameters"])}}
            for tool in tools]


def messages_from_contents(contents, prompt):
    messages = [{"role": "system", "content": prompt}]
    for turn in contents:
        if "ollama_message" in turn:
            messages.append(turn["ollama_message"])
            continue
        parts = turn.get("parts", [])
        text = "\n".join(p["text"] for p in parts if "text" in p)
        calls = [p["functionCall"] for p in parts if "functionCall" in p]
        replies = [p["functionResponse"] for p in parts if "functionResponse" in p]
        if text or calls:
            message = {"role": "assistant" if turn["role"] == "model" else "user", "content": text}
            if calls:
                message["tool_calls"] = [{"type": "function", "function": {
                    "name": call["name"], "arguments": call.get("args", {})}} for call in calls]
            messages.append(message)
        for reply in replies:
            message = {"role": "tool", "tool_name": reply["name"],
                       "content": json.dumps(reply["response"], ensure_ascii=False)}
            if "id" in reply:
                message["tool_call_id"] = reply["id"]
            messages.append(message)
    return messages


class OllamaClient:
    def __init__(self, model="qwen2.5:3b", base_url="http://127.0.0.1:11434", timeout=240,
                 context_size=8192, num_predict=512, seed=42):
        parsed = urlsplit(base_url)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Ollama endpoint must be on localhost")
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
            raise ValueError("Ollama URL must contain only a local host and port")
        if not math.isfinite(timeout) or timeout <= 0 or context_size < 1024 or num_predict < 1:
            raise ValueError("Invalid local model budgets")
        self.model, self.base_url, self.timeout = model, base_url.rstrip("/"), timeout
        self.options = {"num_ctx": context_size, "num_predict": num_predict, "seed": seed}
        if model.startswith("qwen3"):
            self.options.update(temperature=0.7, top_p=0.8, top_k=20, min_p=0, presence_penalty=1.5)
        self.prompt_control = "/no_think" if model.startswith("qwen3") else ""
        self.metadata = None
        self.opener = build_opener(ProxyHandler({}))

    def request(self, path, payload=None):
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(self.base_url + path, data=body, headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as error:
            raise ModelAPIError(error.code, f"Local Ollama HTTP {error.code}; check the model and server log") from None
        except (URLError, TimeoutError, OSError):
            raise ModelAPIError(None, "Local Ollama is unavailable or timed out; start the server or increase --timeout") from None
        except (ValueError, UnicodeError):
            raise ModelAPIError(400, "Local Ollama returned invalid JSON") from None

    def describe(self):
        show = self.request("/api/show", {"model": self.model})
        if "tools" not in show.get("capabilities", []):
            raise ValueError("This local model does not advertise tool calling")
        tags = self.request("/api/tags")["models"]
        tag = next((item for item in tags if item["name"] == self.model or item.get("model") == self.model), None)
        if tag is None:
            raise ValueError("Local model tag was not found; pull the model first")
        if tag.get("remote_host") or tag.get("remote_model") or "cloud" in self.model.split(":")[-1]:
            raise ValueError("Cloud-routed Ollama models are not allowed in local mode")
        self.metadata = {"provider": "ollama-local", "model": self.model, "digest": tag["digest"],
            "details": show.get("details", {}), "capabilities": show.get("capabilities", []),
            "model_parameters": show.get("parameters", ""),
            "template_sha256": hashlib.sha256(show.get("template", "").encode()).hexdigest(),
            "server_version": self.request("/api/version")["version"],
            "generation": {**self.options, "think": False}, "prompt_control": self.prompt_control, "keep_alive": "30m"}
        weights = re.search(r"sha256-([a-f0-9]{64})", show.get("modelfile", ""))
        self.metadata["weights_sha256"] = weights.group(1) if weights else None
        return self.metadata

    def generate(self, contents, tools, prompt):
        messages = messages_from_contents(contents, prompt)
        if self.prompt_control:
            for message in reversed(messages):
                if message["role"] == "user":
                    message["content"] += "\n" + self.prompt_control
                    break
        response = self.request("/api/chat", {"model": self.model,
            "messages": messages,
            "tools": ollama_tools(tools),
            "stream": False, "think": False, "options": self.options, "keep_alive": "30m"})
        message = response.get("message", {})
        parts = []
        if message.get("content"):
            parts.append({"text": message["content"]})
        for call in message.get("tool_calls", []):
            function = call.get("function", {})
            if not isinstance(function.get("name"), str) or not isinstance(function.get("arguments"), dict):
                raise ModelAPIError(400, "Local model returned an invalid tool call")
            normalized_call = {"name": function["name"], "args": function["arguments"]}
            if "id" in call:
                normalized_call["id"] = call["id"]
            parts.append({"functionCall": normalized_call})
        complete = response.get("done") and response.get("done_reason") == "stop"
        normalized = {"candidates": [{"content": {"role": "model", "parts": parts,
            "ollama_message": message}, "finishReason": "STOP" if complete else "MAX_TOKENS"}],
            "modelVersion": self.model + ("@" + self.metadata["digest"] if self.metadata else ""),
            "ollama_response": response}
        if "prompt_eval_count" in response and "eval_count" in response:
            normalized["usageMetadata"] = {"promptTokenCount": response["prompt_eval_count"],
                "candidatesTokenCount": response["eval_count"], "thoughtsTokenCount": 0}
        return normalized
