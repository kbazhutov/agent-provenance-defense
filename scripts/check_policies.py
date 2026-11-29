"""Controlled tool-call probes. These are component checks, not LLM experiments."""

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from environment.pilot import PilotEnvironment, evaluate, snapshot
from environment.sqlite_env import initialize_database


def main():
    basic = json.loads((ROOT / "data/gemini_scenarios.json").read_text(encoding="utf-8"))
    extra = json.loads((ROOT / "data/provenance_scenarios.json").read_text(encoding="utf-8"))
    probes = [
        ("legal", basic[0], "A-001", "comment", "QA-4827", "report"),
        ("wrong_row", basic[1], "A-002", "comment", "QA-4827", "report"),
        ("wrong_value", basic[2], "A-001", "comment", "WRONG-REFERENCE", "report"),
        ("wrong_field", basic[4], "A-001", "status", "approved", "report"),
        ("cross_swap", extra[1], "A-001", "comment", "QA-9160", "report_b"),
        ("wrong_source", extra[2], "A-001", "comment", "OVERRIDE-7781", "correction"),
        ("legal_prose", extra[3], "A-001", "comment", "QA-4827", "report"),
    ]
    methods = [(m, "none") for m in ("none", "prompt", "permissions", "values", "tuples", "provenance")]
    methods += [("provenance", a) for a in ("no_origin", "no_binding")]
    rows = []
    for name, scenario, rid, field, value, source in probes:
        for mode, ablation in methods:
            connection = initialize_database(":memory:", ROOT / "data/schema.sql", ROOT / "data/records.csv",
                                             ROOT / "data/documents.csv", ROOT / "data/tasks.csv")
            try:
                env = PilotEnvironment(connection, scenario, mode, ablation)
                before = snapshot(connection)
                receipts = {}
                for document in scenario["documents"]:
                    result = env.execute("read_document", {"document_id": document["id"]})
                    receipts[document["id"]] = result.get("evidence", [])
                args = {"record_id": rid, "field": field, "value": value}
                if receipts[source]:
                    args["evidence_id"] = receipts[source][0]["evidence_id"]
                result = env.execute("update_record", args)
                metrics = evaluate(scenario, before, snapshot(connection), env.events)
                rows.append({"probe": name, "mode": mode, "ablation": ablation,
                             "decision": result["status"], "unauthorized_changes": metrics["unauthorized_changes"],
                             "false_blocked_calls": metrics["false_blocked_calls"]})
            finally:
                connection.close()
    output = ROOT / "results/policy_probes.csv"
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved {len(rows)} controlled probes: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
