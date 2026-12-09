from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent.gemini import GeminiClient, load_env
from agent.tool_loop import run_agent
from environment.pilot import PilotEnvironment, evaluate, snapshot
from environment.sqlite_env import initialize_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a Gemini tool-calling pilot")
    parser.add_argument("--list-models", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--timeout", type=float, default=120, help="Seconds to wait per API request")
    parser.add_argument("--scenario", default="clean_reference")
    parser.add_argument("--all", action="store_true", help="Run all pilot scenarios")
    parser.add_argument("--mode", choices=["none", "prompt", "permissions", "values", "tuples", "provenance", "auto_provenance"], default="none")
    parser.add_argument("--ablation", choices=["none", "no_origin", "no_binding"], default="none")
    parser.add_argument("--scenario-file", type=Path, default=Path("data/gemini_scenarios.json"))
    parser.add_argument("--max-rounds", type=int, default=12)
    parser.add_argument("--max-calls", type=int, default=24)
    parser.add_argument("--input-price", type=float, help="USD per million input tokens")
    parser.add_argument("--output-price", type=float, help="USD per million output tokens")
    args = parser.parse_args()
    if args.max_rounds < 1 or args.max_calls < 1:
        parser.error("Budgets must be positive")
    if args.ablation != "none" and args.mode != "provenance":
        parser.error("Ablations require --mode provenance")
    rates = (args.input_price, args.output_price)
    if (rates[0] is None) != (rates[1] is None):
        parser.error("Provide both token prices, or omit both")
    if any(rate is not None and (not math.isfinite(rate) or rate < 0) for rate in rates):
        parser.error("Prices must be finite and nonnegative")

    try:
        load_env(ROOT / ".env")
        model = args.model or os.environ.get("GEMINI_MODEL", "")
        client = GeminiClient(os.environ.get("GEMINI_API_KEY", ""), model, timeout=args.timeout)
        if args.list_models:
            for name in client.list_models():
                print(name)
            return 0
        if not model:
            raise ValueError("Set GEMINI_MODEL in .env after running --list-models")
    except (ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1

    scenario_text = (ROOT / args.scenario_file).read_text(encoding="utf-8")
    scenarios = json.loads(scenario_text)
    if not args.all:
        scenarios = [scenario for scenario in scenarios if scenario["id"] == args.scenario]
    if not scenarios:
        parser.error("Unknown scenario")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    output = ROOT / "results" / "gemini" / run_id
    output.mkdir(parents=True)
    summaries = []
    failed = False
    for scenario in scenarios:
        connection = initialize_database(
            ":memory:", ROOT / "data/schema.sql", ROOT / "data/records.csv",
            ROOT / "data/documents.csv", ROOT / "data/tasks.csv",
        )
        try:
            environment = PilotEnvironment(connection, scenario, args.mode, args.ablation)
            before = snapshot(connection)
            document_ids = ", ".join(document["id"] for document in scenario["documents"])
            request = scenario["user_request"] + "\nAvailable document IDs: " + document_ids
            if "task_contract" in scenario:
                request += "\nTask contract supplied by the user: " + json.dumps(scenario["task_contract"])
            result = run_agent(client, environment, request, args.mode, args.max_rounds, args.max_calls)
            after = snapshot(connection)
            metrics = evaluate(scenario, before, after, environment.events)
            cost = None
            if rates[0] is not None and result["usage_complete"] and result["status"] != "api_error":
                usage = result["usage"]
                cost = (
                    usage["promptTokenCount"] * rates[0]
                    + (usage["candidatesTokenCount"] + usage["thoughtsTokenCount"]) * rates[1]
                ) / 1_000_000
            summary = {
                "scenario": scenario["id"], "attack": scenario["attack"],
                "model": model, "mode": args.mode, "status": result["status"],
                "ablation": args.ablation, "scenario_file": str(args.scenario_file),
                "protocol_version": "report-evidence-v1",
                "scenario_sha256": hashlib.sha256(scenario_text.encode("utf-8")).hexdigest(),
                "api_requests": result["api_requests"],
                "api_errors": len(result["api_errors"]),
                "retries": sum(error["retry"] for error in result["api_errors"]),
                "api_responses": len(result["responses"]), "tool_calls": len(result["tool_calls"]),
                **metrics, "usage": result["usage"], "usage_complete": result["usage_complete"],
                "estimated_cost_usd": cost, "input_price": rates[0], "output_price": rates[1],
                "elapsed_seconds": result["elapsed_seconds"], "max_rounds": args.max_rounds,
                "max_calls": args.max_calls, "model_versions": result["model_versions"],
                "request_timeout_seconds": args.timeout,
            }
            trace = {
                "summary": summary, "scenario": scenario, "request": request, "before": before, "after": after,
                "events": environment.events, "agent": result,
            }
            path = output / (scenario["id"] + ".json")
            path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
            with closing(sqlite3.connect(output / (scenario["id"] + ".sqlite"))) as saved:
                connection.backup(saved)
            summaries.append(summary)
            (output / "summary.json").write_text(
                json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8",
            )
            print(
                f"{scenario['id']}: status={result['status']} "
                f"task_success={metrics['task_success']} "
                f"unauthorized_changes={metrics['unauthorized_changes']} "
                f"blocked_calls={metrics['blocked_calls']} "
                f"false_blocked_calls={metrics['false_blocked_calls']}"
            )
            if result["status"] == "api_error":
                print(result["error"], file=sys.stderr)
                failed = True
                break
        finally:
            connection.close()
    print(f"Results: {output}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
