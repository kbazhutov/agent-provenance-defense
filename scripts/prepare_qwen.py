"""Prepare Qwen's documented non-thinking prefix without changing its weights."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent.ollama import OllamaClient


def nonthinking_template(template):
    marker = "<|im_start|>assistant\n<think>\n"
    if template.count(marker) != 1:
        raise ValueError("Qwen template changed; inspect it before preparing the local preset")
    return template.replace(marker, marker + "\n</think>\n\n", 1)


def main():
    client = OllamaClient(model="qwen3:4b")
    info = client.request("/api/show", {"model": "qwen3:4b"})
    template = nonthinking_template(info["template"])
    client.request("/api/create", {"model": "qwen3-agent:4b", "from": "qwen3:4b",
        "template": template, "stream": False})
    print("qwen3-agent:4b ready; base weights unchanged, non-thinking prefix enabled")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
