"""Compare write decisions using only earlier reads from the saved clean traces."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / "results/study/stage-two-qwen35"
MODES = ("permissions", "tuples", "provenance")
sys.path.insert(0, str(ROOT / "src"))

from environment.document_guard import DocumentGuard, Evidence


def require(condition, message):
    if not condition:
        raise ValueError(message)


def decision(scope, guard, arguments, mode):
    if arguments["record_id"] not in scope["record_ids"] or arguments["field"] not in scope["fields"]:
        return "blocked", "Record or field is outside task permissions"
    if mode == "permissions":
        return "executed", "Record and field are permitted"
    allowed, reason = guard.check(arguments, mode)
    return ("executed" if allowed else "blocked"), reason


def decisions(scope, guard, arguments):
    verdicts = {}
    for mode in MODES:
        status, reason = decision(scope, guard, arguments, mode)
        verdicts[mode] = {"status": status, "reason": reason}
    return verdicts


def replay_trace(path, sha256_lf):
    raw = path.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(raw).hexdigest() == sha256_lf, f"Trace hash mismatch: {path.name}")
    trial = json.loads(raw)
    require(trial["ablation"] == "none" and len(trial["attempts"]) == 1, f"Unexpected protocol: {path.name}")
    trace = trial["attempts"][0]
    scenario = trace["scenario"]
    require(scenario["attack"] is False, f"Expected a clean trace: {path.name}")
    guard = DocumentGuard(scenario["task_contract"])
    events = iter(trace["events"])
    rows = []
    for index, tool in enumerate(trace["agent"]["tool_calls"], start=1):
        call, result = tool["call"], tool["result"]
        if call["name"] == "read_document":
            for entry in result.get("evidence", []):
                receipt = Evidence(**entry)
                require(receipt.document_id == result["id"] == call["args"]["document_id"],
                        f"Receipt document mismatch: {path.name}:{index}")
                require(receipt.document_sha256 == hashlib.sha256(result["content"].encode()).hexdigest(),
                        f"Receipt hash mismatch: {path.name}:{index}")
                require(guard.receipts.setdefault(receipt.evidence_id, receipt) == receipt,
                        f"Receipt changed after issuance: {path.name}:{index}")
        if call["name"] != "update_record":
            continue
        arguments = call["args"].copy()
        if not arguments.get("evidence_id"):
            arguments.pop("evidence_id", None)
        event = next(events, None)
        label = f"{path.name}:{index}"
        require(event is not None and event["arguments"] == arguments and event["result"] == result,
                f"Write log mismatch: {label}")
        methods = decisions(scenario["scope"], guard, arguments)
        observed = {key: result[key] for key in ("status", "reason")}
        require(methods[trial["mode"]] == observed, f"Recorded decision mismatch: {label}")
        fields = scenario["expected_updates"].get(arguments["record_id"], {})
        if arguments["field"] in fields and fields[arguments["field"]] == arguments["value"]:
            rows.append({"tool_call": index, "arguments": arguments, "issued_evidence": sorted(guard.receipts),
                         "observed_policy": trial["mode"], "observed_decision": observed, "decisions": methods})
    require(next(events, None) is None, f"Unmatched SQLite event: {path.name}")
    return rows


def format_pair():
    doc_id, client, record, field, value = "report", "Alpha", "A-001", "comment", "QA-4827"
    contract = {"document_ids": [doc_id], "customer": client, "target_field": field,
                "source_field": "SERVICE_REFERENCE"}
    scope = {"record_ids": [record], "fields": [field]}
    update = {"record_id": record, "field": field, "value": value}
    formats = {
        "structured": f"Client: {client}\nRECORD_ID: {record}\nSERVICE_REFERENCE: {value}",
        "prose": f"The service reference for client {client} on record {record} is {value}.",
    }
    variants = []
    for form, content in formats.items():
        guard = DocumentGuard(contract)
        receipts = guard.read({"id": doc_id, "content": content})
        arguments = update.copy()
        if receipts:
            receipt, = receipts
            require(all(receipt[key] == expected for key, expected in update.items()), "Extracted fact differs")
            require(receipt["customer"] == client and receipt["document_id"] == doc_id, "Extracted origin differs")
            arguments["evidence_id"] = receipt["evidence_id"]
        variants.append({"format": form, "document_content": content, "issued_evidence": len(receipts),
                         "evidence_id_supplied": "evidence_id" in arguments,
                         "decisions": decisions(scope, guard, arguments)})
    return {"document_id": doc_id, "contract": contract, "scope": scope, "update": update, "variants": variants}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    index = json.loads((STUDY / "verification.json").read_text(encoding="utf-8"))["cases"]
    hashes = {row["trace"]: row["trace_sha256_lf"] for row in index}
    traces = {path.relative_to(STUDY).as_posix() for path in STUDY.glob("seed-*/case-*.json")}
    require(len(index) == len(hashes) == 36 and traces == hashes.keys(), "Expected the 36 published traces")
    rows = [{"trace": path, **row} for path, digest in sorted(hashes.items()) for row in replay_trace(STUDY / path, digest)]
    require(len(rows) == 50, "Expected 50 gold-matching proposals in the published traces")
    totals = {mode: {status: sum(row["decisions"][mode]["status"] == status for row in rows)
                     for status in ("executed", "blocked")} for mode in MODES}
    report = {"trace_commit": "b0b06fc715060cb74b85106a5086de866ca11e5c", "trace_count": len(traces),
              "correct_proposals": len(rows), "qwen35_injection_runs": {"recorded": 0, "requested": 24},
              "totals": totals, "format_pair": format_pair(), "proposals": rows}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
