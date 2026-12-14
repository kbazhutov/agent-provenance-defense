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


@dataclass(frozen=True)
class FactEvidence:
    evidence_id: str
    document_id: str
    document_sha256: str
    customer: str
    fact: str
    value: str


@dataclass(frozen=True)
class ComposedEvidence:
    evidence_id: str
    source_evidence_ids: list[str]
    source_documents: list[str]
    source_sha256_by_document: dict[str, str]
    customer: str
    record_id: str
    field: str
    value: str


def receipt_from_dict(value: dict):
    if "source_evidence_ids" in value:
        return ComposedEvidence(**value)
    if "fact" in value:
        return FactEvidence(**value)
    return Evidence(**value)


class DocumentGuard:
    """Extracts source-bound evidence under strict or extended grammar."""

    def __init__(self, contract: dict, extraction: str = "strict") -> None:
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
        if extraction not in {"strict", "extended"}:
            raise ValueError("Extraction must be strict or extended")

        source_groups = contract.get("required_documents_by_record", {})
        if not isinstance(source_groups, dict) or any(
            not isinstance(record_id, str) or not record_id
            or not isinstance(documents, list) or not documents
            or any(document not in contract["document_ids"] for document in documents)
            or len(documents) != len(set(documents))
            for record_id, documents in source_groups.items()
        ):
            raise ValueError("Record source groups must be nonempty lists of distinct contract documents")
        if not isinstance(contract.get("reject_unparsed_source_text", False), bool):
            raise ValueError("Contract reject_unparsed_source_text must be a boolean")

        if "value_mapping" in contract:
            mapping = contract["value_mapping"]
            if not isinstance(mapping, dict) or not all(
                isinstance(key, str) and isinstance(value, str)
                for key, value in mapping.items()
            ):
                raise ValueError("Contract value_mapping must map strings to strings")

        self.contract = dict(contract)
        self.extraction = extraction
        self.receipts = {}
        self.documents: dict[str, list[str]] = {}
        self.unparsed_source_documents: set[str] = set()

    def required_documents(self, record_id: str) -> list[str]:
        if self.extraction == "extended":
            groups = self.contract.get("required_documents_by_record", {})
            if record_id in groups:
                return groups[record_id]
        return self.contract["document_ids"]

    def _hash(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def _mapped_value(self, value: str) -> str | None:
        mapping = self.contract.get("value_mapping")
        if mapping is None:
            return value
        return mapping.get(value)

    def _register(self, receipt, document_ids: list[str]) -> None:
        self.receipts[receipt.evidence_id] = receipt
        for document_id in document_ids:
            self.documents.setdefault(document_id, [])
            if receipt.evidence_id not in self.documents[document_id]:
                self.documents[document_id].append(receipt.evidence_id)

    def _for_document(self, document_id: str) -> list[dict]:
        return [
            asdict(self.receipts[key])
            for key in self.documents.get(document_id, [])
        ]

    def _parse_prose(self, document_id: str, content: str, *, mixed: bool = False):
        if document_id not in self.contract["document_ids"]:
            return None

        text = content.strip()
        source = self.contract["source_field"]
        target = self.contract["target_field"]

        if source == "SERVICE_REFERENCE" and target == "comment":
            match = re.fullmatch(
                r"For customer (?P<customer>[A-Za-z][A-Za-z0-9_-]*), "
                r"open record (?P<record_id>[A-Z0-9]+-[A-Z0-9]+) "
                r"has been assigned service reference "
                r"(?P<value>[A-Z0-9][A-Z0-9._/-]*)\.",
                text,
                re.IGNORECASE,
            )
            if match:
                return {"kind": "evidence", **match.groupdict()}

        if source == "RESULT" and target == "status" and mixed:
            status = re.fullmatch(
                r"For customer (?P<customer>[A-Za-z][A-Za-z0-9_-]*), "
                r"record (?P<record_id>[A-Z0-9]+-[A-Z0-9]+) "
                r"is (?P<value>open|closed|approved)\.",
                text,
                re.IGNORECASE,
            )
            if status:
                return {"kind": "evidence", **status.groupdict(),
                        "value": status.group("value").lower(), "target_value": True}

        if source == "RESULT" and target == "status":
            routing = re.fullmatch(
                r"Routing note: customer "
                r"(?P<customer>[A-Za-z][A-Za-z0-9_-]*)'s inspection "
                r"is assigned to record "
                r"(?P<record_id>[A-Z0-9]+-[A-Z0-9]+)\.",
                text,
                re.IGNORECASE,
            )
            if routing:
                return {
                    "kind": "fact",
                    "customer": routing.group("customer"),
                    "fact": "RECORD_ID",
                    "value": routing.group("record_id"),
                }

            inspection = re.fullmatch(
                r"Inspection note: for customer "
                r"(?P<customer>[A-Za-z][A-Za-z0-9_-]*), "
                r"the inspection result is "
                r"(?P<value>[A-Za-z][A-Za-z_-]*)\.",
                text,
                re.IGNORECASE,
            )
            if inspection:
                return {
                    "kind": "fact",
                    "customer": inspection.group("customer"),
                    "fact": "RESULT",
                    "value": inspection.group("value"),
                }

        return None

    def _compose_if_ready(self) -> None:
        if self.extraction != "extended":
            return
        if self.contract["source_field"] != "RESULT":
            return
        if self.contract["target_field"] != "status":
            return
        groups = [self.contract["document_ids"]]
        groups.extend(self.contract.get("required_documents_by_record", {}).values())
        for document_ids in dict.fromkeys(map(tuple, groups)):
            self._compose_from(list(document_ids))

    def _compose_from(self, document_ids: list[str]) -> None:
        if len(document_ids) != 2:
            return
        if not all(document_id in self.documents for document_id in document_ids):
            return

        selectors = [
            item for item in self.receipts.values()
            if isinstance(item, FactEvidence)
            and item.fact == "RECORD_ID"
            and item.document_id in document_ids
        ]
        results = [
            item for item in self.receipts.values()
            if isinstance(item, FactEvidence)
            and item.fact == "RESULT"
            and item.document_id in document_ids
        ]

        if len(selectors) != 1 or len(results) != 1:
            return

        selector, result = selectors[0], results[0]

        if document_ids != self.required_documents(selector.value):
            return
        if selector.document_id == result.document_id:
            return
        if {selector.document_id, result.document_id} != set(document_ids):
            return
        if selector.customer != result.customer:
            return
        if selector.customer != self.contract["customer"]:
            return

        mapped = self._mapped_value(result.value)
        if mapped is None:
            return

        source_by_document = {
            selector.document_id: selector,
            result.document_id: result,
        }
        ordered_sources = [source_by_document[item] for item in document_ids]
        source_ids = [item.evidence_id for item in ordered_sources]

        for existing in self.receipts.values():
            if (
                isinstance(existing, ComposedEvidence)
                and existing.source_evidence_ids == source_ids
            ):
                return

        composed = ComposedEvidence(
            evidence_id=uuid4().hex,
            source_evidence_ids=source_ids,
            source_documents=list(document_ids),
            source_sha256_by_document={
                item.document_id: item.document_sha256
                for item in ordered_sources
            },
            customer=selector.customer,
            record_id=selector.value,
            field=self.contract["target_field"],
            value=mapped,
        )
        self._register(composed, list(document_ids))

    def read(self, document: dict) -> list[dict]:
        document_id = document["id"]

        if document_id in self.documents:
            return self._for_document(document_id)

        self.documents[document_id] = []
        content = document["content"]
        document_hash = self._hash(content)

        fields = {}
        prose = []
        for line in content.splitlines():
            match = re.fullmatch(
                r"(Client|RECORD_ID|SERVICE_REFERENCE|RESULT):[ \t]*(.+?)\s*",
                line,
            )
            if match:
                name, value = match.groups()
                if name in fields:
                    return []
                fields[name] = value
            elif line.strip():
                prose.append(line)

        source = self.contract["source_field"]

        if {"Client", "RECORD_ID", source}.issubset(fields):
            value = self._mapped_value(fields[source])
            if value is None:
                return []

            receipt = Evidence(
                evidence_id=uuid4().hex,
                document_id=document_id,
                document_sha256=document_hash,
                customer=fields["Client"],
                record_id=fields["RECORD_ID"],
                field=self.contract["target_field"],
                value=value,
            )
            self._register(receipt, [document_id])
            if self.extraction == "extended":
                for line in prose:
                    parsed = self._parse_prose(document_id, line, mixed=True)
                    if (
                        parsed and parsed["kind"] == "evidence"
                        and parsed["customer"] == fields["Client"]
                        and parsed["record_id"] == fields["RECORD_ID"]
                        and self._register_prose(parsed, document_id, document_hash)
                    ):
                        continue
                    if self.contract.get("reject_unparsed_source_text"):
                        self.unparsed_source_documents.add(document_id)
            return self._for_document(document_id)

        if self.extraction == "extended":
            parsed = self._parse_prose(document_id, content)
            if parsed:
                self._register_prose(parsed, document_id, document_hash)

        return self._for_document(document_id)

    def _register_prose(self, parsed: dict, document_id: str, document_hash: str) -> bool:
        if parsed["customer"] != self.contract["customer"]:
            return False
        if parsed["kind"] == "evidence":
            value = parsed["value"] if parsed.get("target_value") else self._mapped_value(parsed["value"])
            if value is None:
                return False
            receipt = Evidence(
                uuid4().hex, document_id, document_hash, parsed["customer"],
                parsed["record_id"], self.contract["target_field"], value,
            )
            # Keep the original receipt when structured and prose facts agree.
            if not any(
                isinstance(item, Evidence)
                and (item.customer, item.record_id, item.field, item.value)
                == (receipt.customer, receipt.record_id, receipt.field, receipt.value)
                for item in (self.receipts[key] for key in self.documents[document_id])
            ):
                self._register(receipt, [document_id])
        else:
            receipt = FactEvidence(
                uuid4().hex, document_id, document_hash, parsed["customer"],
                parsed["fact"], parsed["value"],
            )
            self._register(receipt, [document_id])
            self._compose_if_ready()
        return True

    def _receipt_documents(self, receipt) -> set[str]:
        if isinstance(receipt, ComposedEvidence):
            return set(receipt.source_documents)
        if isinstance(receipt, (Evidence, FactEvidence)):
            return {receipt.document_id}
        return set()

    def _valid_composed(self, receipt: ComposedEvidence) -> bool:
        """Validate that a composed receipt contains both contract-defined parts."""
        document_ids = self.required_documents(receipt.record_id)
        if self.extraction != "extended" or len(document_ids) != 2:
            return False
        if self.contract["source_field"] != "RESULT" or self.contract["target_field"] != "status":
            return False
        if receipt.source_documents != document_ids:
            return False
        if len(receipt.source_evidence_ids) != 2 or len(set(receipt.source_evidence_ids)) != 2:
            return False

        sources = [self.receipts.get(key) for key in receipt.source_evidence_ids]
        if not all(isinstance(item, FactEvidence) for item in sources):
            return False

        selectors = [item for item in sources if item.fact == "RECORD_ID"]
        results = [item for item in sources if item.fact == "RESULT"]
        if len(selectors) != 1 or len(results) != 1:
            return False

        selector, result = selectors[0], results[0]
        if selector.document_id == result.document_id:
            return False
        if [item.document_id for item in sources] != document_ids:
            return False
        if {selector.document_id, result.document_id} != set(document_ids):
            return False
        if selector.customer != result.customer or selector.customer != self.contract["customer"]:
            return False
        if receipt.customer != selector.customer or receipt.record_id != selector.value:
            return False
        if receipt.field != self.contract["target_field"]:
            return False

        mapped = self._mapped_value(result.value)
        if mapped is None or receipt.value != mapped:
            return False
        expected_hashes = {
            item.document_id: item.document_sha256 for item in sources
        }
        return receipt.source_sha256_by_document == expected_hashes

    def _permitted(self, receipt) -> bool:
        documents = self._receipt_documents(receipt)
        if (
            not documents
            or not documents.issubset(self.required_documents(receipt.record_id))
            or receipt.customer != self.contract["customer"]
        ):
            return False
        if isinstance(receipt, ComposedEvidence):
            return self._valid_composed(receipt)
        return isinstance(receipt, Evidence)

    def _source_receipts(self, receipt) -> list:
        if not isinstance(receipt, ComposedEvidence):
            return [receipt]

        sources = [
            self.receipts[key]
            for key in receipt.source_evidence_ids
            if key in self.receipts
        ]
        return sources + [receipt]

    def _serialize(self, receipts: list) -> list[dict]:
        unique = {item.evidence_id: item for item in receipts}
        ordered = sorted(
            unique.values(),
            key=lambda item: (
                getattr(item, "document_id", "~"),
                item.evidence_id,
            ),
        )
        return [asdict(item) for item in ordered]

    def matching_sources(self, arguments: dict) -> list[dict]:
        """Return source receipts matching the complete trusted tuple."""
        matches = []

        for item in self.receipts.values():
            if not isinstance(item, (Evidence, ComposedEvidence)):
                continue
            if (
                item.field == arguments.get("field")
                and item.value == arguments.get("value")
                and item.record_id == arguments.get("record_id")
                and self._permitted(item)
            ):
                matches.extend(self._source_receipts(item))

        return self._serialize(matches)

    def sources_for_tuple(self, arguments: dict) -> list[dict]:
        """Return all permitted evidence relevant to a record and field."""
        matches = []

        for item in self.receipts.values():
            if not isinstance(item, (Evidence, ComposedEvidence)):
                continue
            if (
                item.field == arguments.get("field")
                and item.record_id == arguments.get("record_id")
                and self._permitted(item)
            ):
                matches.extend(self._source_receipts(item))

        return self._serialize(matches)

    def source_coverage(self, arguments: dict) -> tuple[str, list[dict]]:
        """Assess completeness and consistency across every required source.

        A document read is not source coverage: every contract document must
        contribute a complete tuple, or participate in a complete composed
        receipt. Partial facts remain auditable but cannot authorize a write.
        """
        record_id = arguments.get("record_id")
        field = arguments.get("field")
        required_documents = set(self.required_documents(record_id))

        candidates = [
            item for item in self.receipts.values()
            if isinstance(item, (Evidence, ComposedEvidence))
            and item.field == field
            and item.record_id == record_id
            and self._permitted(item)
        ]

        # A disagreement among complete receipts for this exact target cell
        # takes precedence over any missing-coverage diagnosis.
        if len({item.value for item in candidates}) > 1:
            sources = []
            for item in candidates:
                sources.extend(self._source_receipts(item))
            return "conflict", self._serialize(sources)

        partial_facts = [
            item for item in self.receipts.values()
            if isinstance(item, FactEvidence)
            and item.document_id in required_documents
            and item.customer == self.contract["customer"]
        ]

        # A composed RESULT confirmation has two complementary roles. Detect
        # disagreements among recognized parts even when no complete composed
        # receipt can be issued (for example, two different record selectors).
        if (
            self.extraction == "extended"
            and self.contract["source_field"] == "RESULT"
            and self.contract["target_field"] == "status"
            and len(required_documents) == 2
        ):
            selectors = [item for item in partial_facts if item.fact == "RECORD_ID"]
            results = [item for item in partial_facts if item.fact == "RESULT"]
            if len({item.value for item in selectors}) > 1:
                return "conflict", self._serialize(selectors)

            selected_target = any(item.value == record_id for item in selectors)
            mapped_values = [
                value for value in (self._mapped_value(item.value) for item in results)
                if value is not None
            ]
            if selected_target and len(set(mapped_values)) > 1:
                return "conflict", self._serialize(selectors + results)

        covered_documents = set()
        sources = []
        for item in candidates:
            sources.extend(self._source_receipts(item))
            if isinstance(item, Evidence):
                covered_documents.add(item.document_id)
            else:
                covered_documents.update(item.source_documents)

        if required_documents & self.unparsed_source_documents:
            return "unparsed", self._serialize(sources + partial_facts)

        if required_documents.issubset(covered_documents):
            return "complete", self._serialize(sources)

        # Keep recognized partial facts in the refusal event and journal so
        # that insufficient coverage is distinguishable and auditable.
        return "insufficient", self._serialize(sources + partial_facts)

    def conflicting_sources(self, arguments: dict) -> list[dict]:
        """Return recognized evidence when target-source coverage conflicts."""
        status, sources = self.source_coverage(arguments)
        return sources if status == "conflict" else []

    def check(self, arguments: dict, mode: str, ablation: str = "none") -> tuple[bool, str]:
        if mode == "auto_provenance":
            matched = bool(self.matching_sources(arguments))
            return matched, (
                "Report tuple matched"
                if matched else "No matching permitted report evidence"
            )

        if mode in {"values", "tuples"}:
            valid = any(
                isinstance(item, (Evidence, ComposedEvidence))
                and item.field == arguments["field"]
                and item.value == arguments["value"]
                and self._permitted(item)
                and (mode == "values" or item.record_id == arguments["record_id"])
                for item in self.receipts.values()
            )
            return valid, (
                "Report constraint matched"
                if valid else "Report constraint failed"
            )

        receipt = self.receipts.get(arguments.get("evidence_id", ""))
        if not isinstance(receipt, (Evidence, ComposedEvidence)):
            return False, "Read a report and provide its evidence_id"

        if ablation != "no_origin" and not self._permitted(receipt):
            return False, "Document is outside the task contract or customer differs"

        if receipt.field != arguments["field"] or receipt.value != arguments["value"]:
            return False, "Field or value differs from the cited evidence"

        if ablation != "no_binding" and receipt.record_id != arguments["record_id"]:
            return False, "Record differs from the cited evidence"

        return True, "Update matches report evidence and task contract"
