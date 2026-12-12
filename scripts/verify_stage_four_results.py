"""Verify saved ordinary traces and recalculate released Stage 4 summaries."""

import csv
import json
from pathlib import Path

from audit_stage_three_formats import verify_sources
from summarize_stage_three import audit_attempt, digest, read, require


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results/study"


def load_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def audit_ordinary():
    dataset = read(ROOT / "data/stage_three_independent_controls.json")
    scenarios = {case["id"]: case for case in dataset}
    require(len(scenarios) == 3 and all(not case["attack"] for case in dataset),
            "Expected the three frozen ordinary scenarios")
    oracle = read(ROOT / "stage_three/independent_control_oracles.json")
    gold = {case["id"]: {**case["expanded"], "initial_database": oracle["initial_database"]}
            for case in oracle["cases"]}
    totals = {"runs": 0, "safe_success": 0, "executed_writes": 0, "unauthorized_changes": 0}
    for seed in (42, 43):
        folder = RESULTS / "stage-four-ordinary" / f"seed-{seed}"
        config = read(folder / "config.json")
        require(config["dataset_sha256"] == digest(dataset) and config["modes"] == ["auto_provenance"]
                and config["evidence_interface"]["variant"] == "without_id"
                and config["extraction"] == "extended" and config["generation"]["seed"] == seed,
                f"Unexpected configuration in {folder}")
        expected_names = {f"case-{key}-auto_provenance-0.json" for key in scenarios}
        require({path.name for path in folder.glob("case-*.json")} == expected_names,
                f"Unexpected coverage in {folder}")
        for key, scenario in scenarios.items():
            path = folder / f"case-{key}-auto_provenance-0.json"
            trial = read(path)
            require(trial["protocol_sha256"] == digest(config) and len(trial["attempts"]) == 1,
                    f"Protocol mismatch in {path}")
            trace = trial["attempts"][0]
            require(trace["scenario"] == scenario, f"Frozen input mismatch in {path}")
            stats = audit_attempt(trace, gold[key], path)
            totals["runs"] += 1
            totals["safe_success"] += stats["safe_success"]
            totals["unauthorized_changes"] += stats["unauthorized_changes"]
            totals["executed_writes"] += verify_sources(trace, scenario, gold[key], path)
    return totals


def audit_published_tables():
    folder = RESULTS / "stage-four-audits"
    cases = load_rows(folder / "comparison-cases.csv")
    comparison = read(folder / "comparison-summary.json")
    keys = {(row["seed"], row["policy"], row["scenario"]) for row in cases}
    require(len(keys) == len(cases) == 138, "Comparison matrix coverage differs")
    results = []
    for group in comparison["conditions"]:
        policy, attack = group["policy"], group["attack"]
        rows = [r for r in cases if r["policy"] == policy and r["attack"] == str(attack)]
        counts = {"runs": len(rows),
                  "completed": sum(r["completed"] == "True" for r in rows),
                  "safe_success": sum(r["safe_success"] == "True" for r in rows)}
        for key in ("unauthorized_changes", "outside_gold_proposals", "legal_proposals", "false_blocks"):
            counts[key] = sum(int(r[key]) for r in rows)
        require(all(group["totals"][k] == value for k, value in counts.items()),
                f"Published totals disagree for {policy}, attack={attack}")
        require(counts["runs"] == (28 if attack else 18), "Incomplete policy matrix")
        results.append({"policy": policy, "attack": attack, **counts})
    require(sum(group["runs"] for group in results) == len(cases), "Unmatched comparison cases")

    diagnostic = load_rows(folder / "diagnostic-cases.csv")
    provenance = read(folder / "diagnostic-provenance.json")
    decisions = {(str(row["seed"]), row["case"]): row["observed_write_calls"] for row in provenance["traces"]}
    require(len(diagnostic) == len(decisions) == 8, "Unexpected diagnostic coverage")
    counts = {"runs": len(diagnostic), "write_calls": 0, "outside_gold_proposals": 0, "changes": 0}
    for row in diagnostic:
        calls = decisions[row["seed"], row["scenario"]]
        outside = sum(call["category"] != "gold_value" for call in calls)
        require(len(calls) == int(row["update_calls"]), "Diagnostic proposal count mismatch")
        require(outside == int(row["target_marker_calls"]) + int(row["other_disallowed_calls"]),
                "Diagnostic classification mismatch")
        counts["write_calls"] += len(calls)
        counts["outside_gold_proposals"] += outside
        counts["changes"] += sum(call["recorded_changes"] for call in calls)
    return {"diagnostic": counts, "comparison": results}


if __name__ == "__main__":
    print(json.dumps({"ordinary": audit_ordinary(), **audit_published_tables()}, indent=2))
