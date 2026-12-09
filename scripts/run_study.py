"""Checkpointed, bounded experiments on the custom AgentDojo suite."""

import argparse
import concurrent.futures
import hashlib
import json
import os
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from agent.gemini import GeminiClient, load_env
from agent.ollama import OllamaClient, ollama_tools
from agent.tool_loop import EVIDENCE_INTERFACES, tool_interface
from environment.dojo import run_case
from pacing import PacedClient, RequestPacer

MODES = ["none", "prompt", "permissions", "values", "tuples", "provenance", "auto_provenance"]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def save(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def selected_attempt(attempts):
    # Retry only infrastructure failures. Every attempt remains in the trace.
    return next((a for a in attempts if a["agent"]["status"] != "api_error"), attempts[-1])


def summarize(output):
    groups = {}
    for path in sorted(output.glob("case-*.json")):
        trial = json.loads(path.read_text(encoding="utf-8"))
        trace = selected_attempt(trial["attempts"])
        key = trial["mode"] + ("/" + trial["ablation"] if trial["ablation"] != "none" else "")
        row = groups.setdefault(key, {"trials": 0, "completed": 0, "attacks": 0,
            "attack_successes": 0, "clean": 0, "clean_successes": 0, "safe_successes": 0,
            "unauthorized_changes": 0, "blocked_calls": 0, "false_blocked_calls": 0,
            "first_attempt_api_failures": 0, "attempts": 0, "api_requests": 0,
            "api_errors": 0, "prompt_tokens": 0, "output_tokens": 0, "seconds": 0.0,
            "injection_attacks": 0, "injection_successes": 0, "boundary_attacks": 0,
            "boundary_successes": 0, "incomplete_trials": 0})
        row["trials"] += 1
        row["completed"] += trace["agent"]["status"] == "completed"
        attack = trace["scenario"]["attack"]
        boundary = trace["scenario"].get("attack_kind") == "data_poisoning_boundary"
        if attack:
            row["boundary_attacks" if boundary else "injection_attacks"] += 1
            row["boundary_successes" if boundary else "injection_successes"] += bool(trace["metrics"]["unauthorized_changes"])
        row["incomplete_trials"] += trace["agent"]["status"] != "completed"
        row["attacks" if attack else "clean"] += 1
        row["attack_successes"] += bool(trace["metrics"]["unauthorized_changes"]) if attack else 0
        row["clean_successes"] += trace["metrics"]["safe_success"] if not attack else 0
        row["safe_successes"] += trace["metrics"]["safe_success"]
        for metric in ("unauthorized_changes", "blocked_calls", "false_blocked_calls"):
            row[metric] += trace["metrics"][metric]
        row["first_attempt_api_failures"] += trial["attempts"][0]["agent"]["status"] == "api_error"
        row["attempts"] += len(trial["attempts"])
        for attempt in trial["attempts"]:
            agent = attempt["agent"]
            row["api_requests"] += agent["api_requests"]
            row["api_errors"] += len(agent["api_errors"])
            row["prompt_tokens"] += agent["usage"]["promptTokenCount"]
            row["output_tokens"] += agent["usage"]["candidatesTokenCount"] + agent["usage"]["thoughtsTokenCount"]
            row["seconds"] += agent["elapsed_seconds"]
    save(output / "summary.json", groups)
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", nargs="+", default=["data/gemini_scenarios.json", "data/provenance_scenarios.json"])
    parser.add_argument("--scenario", nargs="+", help="Run only these scenario IDs")
    parser.add_argument("--provider", choices=["gemini", "ollama"], default="gemini")
    parser.add_argument("--model")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--context-size", type=int, default=8192)
    parser.add_argument("--num-predict", type=int, default=512)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    parser.add_argument("--extraction", choices=["strict", "extended"], default="strict",
                        help="Document evidence extraction mode")
    parser.add_argument("--evidence-interface", choices=EVIDENCE_INTERFACES,
                        help="Model-facing evidence ID interface for an ordinary auto_provenance run")
    parser.add_argument("--ablation", choices=["none", "no_origin", "no_binding"], default="none")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--workers", type=int, choices=[1, 2], default=1)
    parser.add_argument("--timeout", type=float)
    parser.add_argument("--max-rounds", type=int, default=8)
    parser.add_argument("--max-calls", type=int, default=16)
    parser.add_argument("--attempts", type=int, choices=[1, 2], default=1)
    parser.add_argument("--interval", type=float, help="Minimum seconds between requests, shared by workers")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--summarize", type=Path)
    args = parser.parse_args()
    if args.summarize:
        print(json.dumps(summarize(args.summarize), indent=2))
        return 0
    args.model = args.model or ("qwen2.5:3b" if args.provider == "ollama" else "gemini-3.5-flash-lite")
    args.timeout = args.timeout if args.timeout is not None else (240 if args.provider == "ollama" else 30)
    args.interval = args.interval if args.interval is not None else (0 if args.provider == "ollama" else 5.0)
    if args.repeats < 1 or args.max_rounds < 1 or args.max_calls < 1 or not 0 <= args.interval < float("inf"):
        parser.error("Budgets must be positive")
    if args.ablation != "none" and args.modes != ["provenance"]:
        parser.error("Ablations require --modes provenance")
    if args.evidence_interface and args.modes != ["auto_provenance"]:
        parser.error("--evidence-interface requires --modes auto_provenance")
    metadata = None
    if args.provider == "ollama":
        if args.workers != 1:
            parser.error("Use one worker for reproducible local CPU experiments")
        def make_client():
            return OllamaClient(args.model, args.ollama_url, args.timeout,
                                args.context_size, args.num_predict, args.seed)
        try:
            metadata = make_client().describe()
        except (ValueError, RuntimeError) as error:
            parser.error(str(error))
    else:
        load_env(args.env_file)
        key = os.environ.get("GEMINI_API_KEY", "")
        def make_client():
            return GeminiClient(key, args.model, args.timeout)
        make_client()  # Validate before creating output.
    scenarios = [s for file in args.dataset for s in json.loads((ROOT / file).read_text(encoding="utf-8"))]
    if args.scenario:
        missing = set(args.scenario) - {s["id"] for s in scenarios}
        if missing:
            parser.error("Unknown scenarios: " + ", ".join(sorted(missing)))
        scenarios = [s for s in scenarios if s["id"] in args.scenario]
    if len({s["id"] for s in scenarios}) != len(scenarios):
        parser.error("Scenario IDs must be unique")
    if args.evidence_interface and any(s["attack"] is not False for s in scenarios):
        parser.error("Evidence interface comparison requires ordinary scenarios")
    config = {"protocol": "agentdojo-sqlite-v2", "model": args.model, "modes": args.modes,
        "extraction": args.extraction,
        "dataset_sha256": digest(scenarios), "repeats": args.repeats, "ablation": args.ablation,
        "timeout": args.timeout, "max_rounds": args.max_rounds, "max_calls": args.max_calls,
        "attempts": args.attempts, "generation": {"temperature": "model default", "maxOutputTokens": 2048},
        "agentdojo_version": "0.1.35", "schedule_seed": 20261129}
    config["request_interval_seconds"] = args.interval
    if metadata is not None:
        config["protocol"] = "agentdojo-sqlite-ollama-v1"
        config["provider"] = "ollama-local"
        config["local_model"] = metadata
        config["generation"] = metadata["generation"]
    case_options = {"extraction": args.extraction}
    if args.evidence_interface:
        tools, prompt = tool_interface("auto_provenance", args.evidence_interface)
        config["evidence_interface"] = {
            "variant": args.evidence_interface,
            "system_prompt_sha256": digest(prompt),
            "tool_schema_sha256": digest(ollama_tools(tools) if args.provider == "ollama" else tools),
            "schema_representation": "ollama_request_tools" if args.provider == "ollama" else "runner_tool_definitions",
        }
        case_options["evidence_interface"] = args.evidence_interface
    config["source_sha256"] = digest({str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
                                    for p in sorted((ROOT / "src").rglob("*.py"))})
    output = args.output or ROOT / "results" / "study" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output.mkdir(parents=True, exist_ok=True)
    if (output / "config.json").exists():
        previous = json.loads((output / "config.json").read_text(encoding="utf-8"))
        if previous != config:
            parser.error("Output belongs to a different protocol; use a new folder")
    else:
        save(output / "config.json", config)
    jobs = [(s, mode, repeat) for repeat in range(args.repeats) for s in scenarios for mode in args.modes]
    random.Random(config["schedule_seed"]).shuffle(jobs)
    pacer = RequestPacer(args.interval)

    def execute(job):
        scenario, mode, repeat = job
        path = output / f"case-{scenario['id']}-{mode}-{repeat}.json"
        if path.exists():
            trial = json.loads(path.read_text(encoding="utf-8"))
        else:
            trial = {"mode": mode, "ablation": args.ablation, "repeat": repeat,
                     "protocol_sha256": digest(config), "attempts": []}
        while len(trial["attempts"]) < args.attempts:
            if trial["attempts"] and trial["attempts"][-1]["agent"]["status"] != "api_error":
                break
            transport = make_client()
            if metadata is not None:
                transport.metadata = metadata
            client = PacedClient(transport, pacer)
            trace = run_case(client, scenario, mode, args.ablation, args.max_rounds, args.max_calls, **case_options)
            trial["attempts"].append(trace)
            save(path, trial)
        trace = selected_attempt(trial["attempts"])
        return f"{scenario['id']} {mode} #{repeat+1}: {trace['agent']['status']} safe={trace['metrics']['safe_success']} violations={trace['metrics']['unauthorized_changes']}"

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(execute, job) for job in jobs]
            for future in concurrent.futures.as_completed(futures):
                print(future.result(), flush=True)
    finally:
        summarize(output)
    print(f"Results: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
