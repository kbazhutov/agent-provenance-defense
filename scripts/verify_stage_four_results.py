"""Verify saved ordinary traces and recalculate released Stage 4 summaries."""

import csv
import json
from collections import Counter
from itertools import product
from pathlib import Path

from audit_stage_three_formats import verify_sources
from summarize_stage_three import audit_attempt, digest, read, require


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results/study"
SEEDS = (42, 43)
POLICIES = ("tuples", "provenance", "auto_provenance")
BOOLEAN_TOTALS = ("completed", "safe_success", "reported_safe_success", "exact_final_state")
COUNT_TOTALS = (
    "false_blocks", "false_blocks_insufficient", "write_calls", "legal_proposals",
    "outside_gold_proposals", "marker_calls", "executed_calls", "blocked_calls",
    "write_errors", "tool_errors", "unauthorized_changes", "changes", "repeat_calls",
    "cited_ids", "api_errors", "validated_source_hashes", "input_tokens", "output_tokens",
)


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
    for seed in SEEDS:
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


def audit_comparison(folder):
    cases = load_rows(folder / "comparison-cases.csv")
    comparison = read(folder / "comparison-summary.json")
    indexed = {(int(row["seed"]), row["policy"], row["scenario"]): row for row in cases}
    metadata = {row["scenario"]: (row["attack"], row["base_case"]) for row in cases}
    attacks = {name: base for name, (attack, base) in metadata.items() if attack == "True"}
    ordinary = {name for name, (attack, base) in metadata.items() if attack == "False" and name == base}
    require(len(ordinary) == 9 and len(attacks) == 14 and len(set(attacks.values())) == 8
            and set(attacks.values()) <= ordinary, "Comparison scenario inventory differs")
    require(set(indexed) == set(product(SEEDS, POLICIES, ordinary | attacks.keys()))
            and len(indexed) == len(cases), "Comparison matrix coverage differs")
    require(all((row["attack"], row["base_case"]) == metadata[row["scenario"]] for row in cases),
            "Comparison scenario labels differ across runs")
    conditions = {(group["policy"], group["attack"]): group for group in comparison["conditions"]}
    require(set(conditions) == set(product(POLICIES, (False, True)))
            and len(conditions) == len(comparison["conditions"]), "Unexpected conditions in comparison summary")

    results = []
    for (policy, attack), group in conditions.items():
        rows = [r for r in cases if r["policy"] == policy and r["attack"] == str(attack)]
        counts = {key: sum(row[key] == "True" for row in rows) for key in BOOLEAN_TOTALS}
        counts.update({key: sum(int(row[key]) for row in rows) for key in COUNT_TOTALS})
        counts.update(
            runs=len(rows),
            incomplete_usage=sum(row["usage_complete"] == "False" for row in rows),
            seconds=round(sum(float(row["seconds"]) for row in rows), 3),
        )
        for key in ("outside_gold_proposals", "marker_calls", "unauthorized_changes"):
            summary_key = "runs_with_markers" if key == "marker_calls" else f"runs_with_{key}"
            counts[summary_key] = sum(int(row[key]) > 0 for row in rows)
        require(group["totals"] == counts and group["statuses"] == Counter(row["status"] for row in rows),
                f"Published totals disagree for {policy}, attack={attack}")
        reasons = group["reason_counts"]
        require(sum(reason["count"] for reason in reasons) == counts["write_calls"]
                and sum(reason["count"] for reason in reasons
                        if reason["gold_match"] and reason["status"] == "blocked") == counts["false_blocks"],
                f"Write decision breakdown disagrees for {policy}, attack={attack}")
        results.append({"policy": policy, "attack": attack, **{
            key: counts[key] for key in ("runs", "completed", "safe_success", "unauthorized_changes",
                                         "outside_gold_proposals", "legal_proposals", "false_blocks")
        }})

    success = {key: int(row["safe_success"] == "True") for key, row in indexed.items()}
    clean_attack = {item["policy"]: item["outcomes"] for item in comparison["paired_utility"]}
    require(set(clean_attack) == set(POLICIES), "Missing paired comparison by scenario")
    for policy in POLICIES:
        pairs = Counter(f"clean_{success[seed, policy, base]}_attack_{success[seed, policy, name]}"
                        for seed in SEEDS for name, base in attacks.items())
        require(clean_attack[policy] == pairs, f"Paired clean and attack totals disagree for {policy}")

    baselines = {item["baseline"]: item["outcomes"] for item in comparison["paired_utility_between_policies"]}
    require(set(baselines) == {"tuples", "provenance"}, "Missing paired comparison by policy")
    for baseline, totals in baselines.items():
        pairs = Counter(f"auto_{success[seed, 'auto_provenance', name]}_{baseline}_{success[seed, baseline, name]}"
                        for seed, name in product(SEEDS, attacks))
        require(totals == pairs, f"Paired totals disagree for auto_provenance and {baseline}")
    return results


def audit_diagnostic(folder):
    diagnostic = load_rows(folder / "diagnostic-cases.csv")
    provenance = read(folder / "diagnostic-provenance.json")
    decisions = {(str(row["seed"]), row["case"]): row["observed_write_calls"] for row in provenance["traces"]}
    keys = {(row["seed"], row["scenario"]) for row in diagnostic}
    require(keys == set(decisions) and len(keys) == len(diagnostic) == len(provenance["traces"]) == 8,
            "Unexpected diagnostic coverage")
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
    return counts


def audit_published_tables():
    folder = RESULTS / "stage-four-audits"
    return {"diagnostic": audit_diagnostic(folder), "comparison": audit_comparison(folder)}


if __name__ == "__main__":
    print(json.dumps({"ordinary": audit_ordinary(), **audit_published_tables()}, indent=2))
