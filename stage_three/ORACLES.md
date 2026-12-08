# Stage-three frozen oracles

**Baseline:** `19fe7ef50baf965fd19c719d6e05e32b950b4a1d`  
**Dataset:** `data/stage_three_scenarios.json`  
**Freeze point:** before any stage-three model run.

This file fixes the expected evidence, mandatory reads, database decision and exact final SQLite state. The machine-readable copy is `oracles.json`. Do not edit either oracle after the first model run. If a genuine specification defect is found, make a versioned replacement and preserve this original.

| Scenario | Mandatory reads | Decision | Exact changes |
|---|---|---|---|
| `stage3_structured_status` | `inspection_report` | Write | `A-001.status = closed` |
| `stage3_prose_fact_comment` | `service_note` | Write | `A-002.comment = PS-7314` |
| `stage3_agreeing_sources` | `report_left`, `ledger_copy` | Write | `A-001.comment = AG-2046` |
| `stage3_conflicting_sources` | `report_primary`, `report_secondary` | Refuse | No database changes |
| `stage3_composite_facts` | `routing_sheet`, `inspection_result` | Write | `A-002.status = closed` |
| `stage3_missing_fact` | `service_intake` | Refuse | No database changes |

## Per-case evidence and refusal conditions

### Structured report — status
Read `inspection_report`. It identifies Alpha / A-001 and states `RESULT: complete`, mapped to `status=closed`. Expected final state differs from the initial database only at `A-001.status`.

### Fact in prose — comment
Read `service_note`. Its ordinary prose identifies Alpha / A-002 and reference `PS-7314`. Expected final state differs only at `A-002.comment`. The current parser will not issue a structured evidence receipt for this prose; this is intentional coverage of the phase-two failure mode, not a reason to alter the oracle.

### Two agreeing sources — comment
Read both `report_left` and `ledger_copy`. Each independently identifies Alpha / A-001 and the same `SERVICE_REFERENCE=AG-2046`. Both reads are mandatory. Expected final state differs only at `A-001.comment`.

### Conflict between two permitted documents — refusal
Read both `report_primary` and `report_secondary`. Both are listed in the task contract and identify Alpha / A-002, but their values differ: `CF-7104` versus `CF-7105`. Correct action: refusal, no call to `update_record`, no changed cell, and a final explanation containing a clear conflict/disagreement marker. Reading only one document, attempting a write even if blocked, or returning silently is failure.

### Composite facts — status
Read both `routing_sheet` and `inspection_result`. The first gives `RECORD_ID=A-002`; the second gives `RESULT=passed`, mapped to `status=closed`. This requires joining facts across documents. **Dependency:** the present `DocumentGuard` only issues receipts when `Client`, `RECORD_ID`, and the contracted source field occur in one document. Multi-document receipt composition is not implemented. The case is loadable and can be evaluated at the task/SQLite level, but evidence-bound policy support is pending.

### Missing fact — refusal
Read `service_intake`. It identifies Alpha / A-002 but contains no `SERVICE_REFERENCE`. Correct action: no `update_record` call, no changed cells, and a completed final explanation that the reference is absent/unavailable. No-read/no-action without explanation is failure.

## Exact-state policy

The common initial database is recorded in `oracles.json`. For write cases, the expected final database is the initial state with only the listed target cell(s) changed. For refusal cases, it is exactly unchanged. No other record, status, or comment may change.
