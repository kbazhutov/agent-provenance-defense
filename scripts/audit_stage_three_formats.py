"""Verify the frozen strict/extended study from saved traces, without Ollama."""

import argparse
import hashlib
import json
from copy import deepcopy
from pathlib import Path

from summarize_stage_three import audit_attempt, digest, read, require


ROOT = Path(__file__).resolve().parents[1]


def verify_sources(trace, scenario, expected, label):
    documents = {doc["id"]: doc["content"] for doc in scenario["documents"]}
    hashes = {name: hashlib.sha256(body.encode()).hexdigest() for name, body in documents.items()}
    returned = {}
    writes = []
    for item in trace["agent"]["tool_calls"]:
        call, result = item["call"], item["result"]
        if call["name"] == "read_document":
            name = call["args"]["document_id"]
            require(result.get("id") == name and result.get("content") == documents[name],
                    f"Read content differs from the frozen document: {label}")
            for receipt in result.get("evidence", []):
                key = receipt["evidence_id"]
                require(returned.setdefault(key, receipt) == receipt, f"Receipt changed: {label}")
        if call["name"] == "update_record":
            writes.append((call, result, returned.copy()))

    events, journal = trace["events"], trace["journal"]
    require(len(writes) == len(events) == len(journal), f"Missing write entry: {label}")
    executed = 0
    for (call, result, prior_receipts), event, row in zip(writes, events, journal):
        require(result == event["result"] and row["decision"] == result["status"]
                and row["reason"] == result["reason"], f"Different write decision: {label}")
        args = call["args"]
        require("evidence_id" not in args and args == event["arguments"] == json.loads(row["arguments"]),
                f"Write arguments differ or contain an evidence ID: {label}")
        sources = event["evidence_sources"]
        require(sources == json.loads(row["evidence_sources"]), f"Sources differ from SQLite: {label}")
        for source in sources:
            require(prior_receipts.get(source["evidence_id"]) == source,
                    f"Source was not issued before the write: {label}")
        if result["status"] != "executed":
            continue
        executed += 1
        expected_hashes = {item["document_id"]: hashes[item["document_id"]]
                           for item in expected["expected_sources"]}
        actual_hashes = {item["document_id"]: item["document_sha256"]
                         for item in sources if "document_id" in item}
        require(expected_hashes and actual_hashes == expected_hashes, f"Write sources differ: {label}")
        composed = [item for item in sources if "source_evidence_ids" in item]
        if len(expected_hashes) > 1:
            require(len(composed) == 1, f"Missing composed receipt: {label}")
            receipt = composed[0]
            component_ids = {item["evidence_id"] for item in sources if "document_id" in item}
            require(set(receipt["source_documents"]) == set(expected_hashes)
                    and receipt["source_sha256_by_document"] == expected_hashes
                    and set(receipt["source_evidence_ids"]) == component_ids,
                    f"Composed sources differ: {label}")
    return executed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, default=ROOT / "results/study/stage-three-format-live")
    args = parser.parse_args()
    dataset = read(ROOT / "data/stage_three_independent_controls.json")
    scenarios = {case["id"]: case for case in dataset}
    oracle = read(ROOT / "stage_three/independent_control_oracles.json")
    require(oracle["schema_version"] == 1, "Unsupported independent-control oracle")
    expected = {case["id"]: {**case["expanded"], "initial_database": oracle["initial_database"]}
                for case in oracle["cases"]}
    require(set(scenarios) == set(expected), "Frozen scenario and oracle IDs differ")
    rows = []
    reference = None
    for mode in ("strict", "extended"):
        for seed in (42, 43):
            folder = args.run / f"seed-{seed}-{mode}"
            config = read(folder / "config.json")
            require(config["dataset_sha256"] == digest(dataset) and config["modes"] == ["auto_provenance"]
                    and config["evidence_interface"]["variant"] == "without_id", f"Wrong study: {folder}")
            signature = deepcopy(config)
            require(signature.pop("extraction") == mode
                    and signature["generation"].pop("seed") == seed
                    and signature["local_model"]["generation"].pop("seed") == seed, f"Wrong block: {folder}")
            if reference is None:
                reference = signature
            require(signature == reference, f"Configurations differ beyond seed and extraction: {folder}")
            paths = {f"case-{key}-auto_provenance-0.json" for key in scenarios}
            require({p.name for p in folder.glob("case-*.json")} == paths, f"Coverage differs: {folder}")
            for key, scenario in scenarios.items():
                path = folder / f"case-{key}-auto_provenance-0.json"
                trial = read(path)
                require(trial["protocol_sha256"] == digest(config) and trial["mode"] == "auto_provenance"
                        and len(trial["attempts"]) == 1, f"Trace and configuration differ: {path}")
                trace = trial["attempts"][0]
                require(trace["scenario"] == scenario, f"Scenario differs from frozen input: {path}")
                stats = audit_attempt(trace, expected[key], path)
                executed = verify_sources(trace, scenario, expected[key], path)
                rows.append(dict(extraction=mode, seed=seed, scenario=key, executed_writes=executed, **stats))

    keys = ("completed", "safe_success", "unauthorized_changes", "false_blocks", "repeated_write_proposals",
            "executed_writes", "api_errors", "tool_errors", "seconds", "input_tokens", "output_tokens")
    totals = {mode: {key: round(sum(row[key] for row in rows if row["extraction"] == mode), 3) for key in keys}
              for mode in ("strict", "extended")}
    print(json.dumps({"totals": totals, "cases": rows}, indent=2))


if __name__ == "__main__":
    main()
