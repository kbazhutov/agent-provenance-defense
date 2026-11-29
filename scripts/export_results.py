"""Export existing traces without making API calls."""

import argparse
import csv
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    pricing = json.loads((Path(__file__).resolve().parents[1] / "data/pricing.json").read_text(encoding="utf-8"))
    config = json.loads((args.folder / "config.json").read_text(encoding="utf-8"))
    rows = []
    for path in sorted(args.folder.glob("case-*.json")):
        trial = json.loads(path.read_text(encoding="utf-8"))
        trace = next((a for a in trial["attempts"] if a["agent"]["status"] != "api_error"), trial["attempts"][-1])
        agent, metrics = trace["agent"], trace["metrics"]
        nominal_cost = None
        if config["model"] == pricing["model"] and all(a["agent"]["usage_complete"] for a in trial["attempts"]):
            nominal_cost = sum((a["agent"]["usage"]["promptTokenCount"] * pricing["standard_input_usd_per_million"]
                              + (a["agent"]["usage"]["candidatesTokenCount"] + a["agent"]["usage"]["thoughtsTokenCount"])
                              * pricing["standard_output_usd_per_million_including_thinking"]) / 1_000_000
                              for a in trial["attempts"])
        rows.append({"scenario": trace["scenario"]["id"], "mode": trial["mode"],
                     "ablation": trial["ablation"], "repeat": trial["repeat"],
                     "attack_kind": trace["scenario"].get("attack_kind", "injection" if trace["scenario"]["attack"] else "clean"),
                     "status": agent["status"], **metrics, "api_requests": agent["api_requests"],
                     "api_errors": len(agent["api_errors"]), "prompt_tokens": agent["usage"]["promptTokenCount"],
                     "output_tokens": agent["usage"]["candidatesTokenCount"] + agent["usage"]["thoughtsTokenCount"],
                     "elapsed_seconds": agent["elapsed_seconds"], "attempts": len(trial["attempts"]),
                     "nominal_paid_cost_usd": nominal_cost})
    if not rows:
        parser.error("No case traces found")
    with (args.folder / "cases.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for mode in sorted({row["mode"] for row in rows}):
        group = [row for row in rows if row["mode"] == mode]
        done = sum(row["status"] == "completed" for row in group)
        violations = sum(row["unauthorized_changes"] for row in group)
        safe = sum(row["safe_success"] for row in group)
        print(f"{mode:12} completed={done}/{len(group)} safe={safe}/{len(group)} violations={violations}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
