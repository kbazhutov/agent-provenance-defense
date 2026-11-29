"""Retry API-interrupted cases in a new folder, keeping the original experiment."""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def pending_groups(source):
    groups = {}
    for path in sorted(source.glob("case-*.json")):
        trial = json.loads(path.read_text(encoding="utf-8"))
        if any(a["agent"]["status"] != "api_error" for a in trial["attempts"]):
            continue
        group = groups.setdefault((trial["mode"], trial["ablation"]), {})
        scenario = trial["attempts"][-1]["scenario"]
        group[scenario["id"]] = scenario
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    args = parser.parse_args()
    source = (ROOT / args.source).resolve()
    config = json.loads((source / "config.json").read_text(encoding="utf-8"))
    groups = pending_groups(source)
    if not groups:
        print("No API-interrupted cases to retry.")
        return 0
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6]
    output = ROOT / "results/study" / ("retry-" + run_id)
    output.mkdir(parents=True)
    (output / "recovery.json").write_text(json.dumps({"source_label": source.name,
        "source_protocol": config, "purpose": "One additional attempt for API errors only; original files unchanged"}, indent=2), encoding="utf-8")
    for (mode, ablation), scenarios in groups.items():
        group = output / (mode + "-" + ablation)
        group.mkdir()
        dataset = group / "input_scenarios.json"
        dataset.write_text(json.dumps(list(scenarios.values()), ensure_ascii=False, indent=2), encoding="utf-8")
        command = [sys.executable, "-u", str(ROOT / "scripts/run_study.py"),
                   "--dataset", str(dataset), "--model", config["model"],
                   "--modes", mode, "--ablation", ablation, "--output", str(group),
                   "--timeout", str(config["timeout"]), "--max-rounds", str(config["max_rounds"]),
                   "--max-calls", str(config["max_calls"]), "--interval", str(config.get("request_interval_seconds", 5)),
                   "--env-file", str(args.env_file)]
        code = subprocess.call(command, cwd=ROOT)
        if code:
            return code
    print(f"Retry results: {output}. Original results remain in {source}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
