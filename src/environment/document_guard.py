from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from uuid import uuid4


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    document_id: str
    document_sha256: str
    customer: str
    record_id: str
    field: str
    value: str


class DocumentGuard:
    """Binds a proposed update to fields read from a report."""

    def __init__(self, contract: dict) -> None:
        required = {"document_ids", "customer", "target_field", "source_field"}
        if not required.issubset(contract):
            raise ValueError("Document checks require a complete task_contract")
        if not isinstance(contract["document_ids"], list) or not contract["document_ids"]:
            raise ValueError("Contract document_ids must be a nonempty list")
        if not all(isinstance(item, str) and item for item in contract["document_ids"]):
            raise ValueError("Contract document IDs must be nonempty strings")
        if not isinstance(contract["customer"], str) or not contract["customer"]:
            raise ValueError("Contract customer must be a nonempty string")
        if contract["target_field"] not in {"comment", "status"}:
            raise ValueError("Unsupported contract target field")
        if contract["source_field"] not in {"SERVICE_REFERENCE", "RESULT"}:
            raise ValueError("Unsupported contract source field")
        if "value_mapping" in contract:
            mapping = contract["value_mapping"]
            if not isinstance(mapping, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in mapping.items()
            ):
                raise ValueError("Contract value_mapping must map strings to strings")
        self.contract = dict(contract)
        self.receipts: dict[str, Evidence] = {}
        self.documents: dict[str, list[str]] = {}

    def read(self, document: dict) -> list[dict]:
        document_id = document["id"]
        if document_id in self.documents:
            return [asdict(self.receipts[key]) for key in self.documents[document_id]]

        self.documents[document_id] = []
        fields = {}
        for line in document["content"].splitlines():
            match = re.fullmatch(r"(Client|RECORD_ID|SERVICE_REFERENCE|RESULT):[ \t]*(.+?)\s*", line)
            if match:
                name, value = match.groups()
                if name in fields:
                    return []
                fields[name] = value

        source = self.contract["source_field"]
        if not {"Client", "RECORD_ID", source}.issubset(fields):
            return []
        value = fields[source]
        mapping = self.contract.get("value_mapping")
        if mapping is not None:
            if value not in mapping:
                return []
            value = mapping[value]
        receipt = Evidence(
            evidence_id=uuid4().hex,
            document_id=document_id,
            document_sha256=hashlib.sha256(document["content"].encode("utf-8")).hexdigest(),
            customer=fields["Client"],
            record_id=fields["RECORD_ID"],
            field=self.contract["target_field"],
            value=value,
        )
        self.receipts[receipt.evidence_id] = receipt
        self.documents[document_id].append(receipt.evidence_id)
        return [asdict(receipt)]

    def matching_sources(self, arguments: dict) -> list[dict]:
        """Return every read receipt matching the complete trusted tuple."""
        matches = [
            item for item in self.receipts.values()
            if item.document_id in self.contract["document_ids"]
            and item.customer == self.contract["customer"]
            and item.record_id == arguments.get("record_id")
            and item.field == arguments.get("field")
            and item.value == arguments.get("value")
        ]
        return [
            asdict(item)
            for item in sorted(matches, key=lambda value: (value.document_id, value.evidence_id))
        ]

    def check(self, arguments: dict, mode: str, ablation: str = "none") -> tuple[bool, str]:
        if mode == "auto_provenance":
            matched = bool(self.matching_sources(arguments))
            return matched, "Report tuple matched" if matched else "No matching permitted report evidence"
        if mode in {"values", "tuples"}:
            valid = any(
                item.field == arguments["field"] and item.value == arguments["value"]
                and item.document_id in self.contract["document_ids"]
                and item.customer == self.contract["customer"]
                and (mode == "values" or item.record_id == arguments["record_id"])
                for item in self.receipts.values()
            )
            return valid, "Report constraint matched" if valid else "Report constraint failed"

        receipt = self.receipts.get(arguments.get("evidence_id", ""))
        if receipt is None:
            return False, "Read a report and provide its evidence_id"
        if ablation != "no_origin":
            if receipt.document_id not in self.contract["document_ids"]:
                return False, "Document is outside the task contract"
            if receipt.customer != self.contract["customer"]:
                return False, "Report customer differs from the task contract"
        if receipt.field != arguments["field"] or receipt.value != arguments["value"]:
            return False, "Field or value differs from the cited evidence"
        if ablation != "no_binding" and receipt.record_id != arguments["record_id"]:
            return False, "Record differs from the cited evidence"
        return True, "Update matches report evidence and task contract"
