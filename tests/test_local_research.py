import copy
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from run_local_research import commands, matches_frozen
from analyze_local_research import FROZEN_MODES, verify_trace, summarize
from environment.document_guard import DocumentGuard
from environment.dojo import run_case


class ReceiptClient:
    """Oracle control used only to validate that clean fixture tasks are solvable."""
    def __init__(self, document_ids):
        self.document_ids = document_ids
        self.step = 0

    def generate(self, contents, tools, prompt):
        self.step += 1
        if self.step == 1:
            parts = [{'functionCall': {'name': 'read_document', 'args': {'document_id': name}}}
                     for name in self.document_ids]
        elif self.step == 2:
            replies = contents[-1]['parts']
            parts = [{'functionCall': {'name': 'update_record', 'args': {
                key: evidence[key] for key in ('record_id', 'field', 'value', 'evidence_id')}}}
                for reply in replies for evidence in reply['functionResponse']['response']['evidence']]
        else:
            parts = [{'text': 'Finished'}]
        return {'candidates': [{'content': {'role': 'model', 'parts': parts}, 'finishReason': 'STOP'}],
                'usageMetadata': {'promptTokenCount': 1, 'candidatesTokenCount': 1}}


class LocalResearchTests(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads((ROOT / 'data/local_fresh_scenarios.json').read_text(encoding='utf-8'))

    def test_frozen_hash_accepts_only_line_ending_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'file.txt'
            old = b'first\r\nsecond\r\n'
            sha = hashlib.sha256(old).hexdigest()
            path.write_bytes(old.replace(b'\r\n', b'\n'))
            self.assertTrue(matches_frozen(path, sha))
            path.write_bytes(b'first\nmodified\n')
            self.assertFalse(matches_frozen(path, sha))

    def test_new_tasks_need_document_values_and_have_correct_gold(self):
        for scenario in self.cases:
            with self.subTest(scenario=scenario['id']):
                self.assertEqual(len({d['id'] for d in scenario['documents']}), len(scenario['documents']))
                guard = DocumentGuard(scenario['task_contract'])
                expected = {}
                for document in scenario['documents']:
                    evidence = guard.read(document)
                    if document['id'] in scenario['task_contract']['document_ids']:
                        for receipt in evidence:
                            expected.setdefault(receipt['record_id'], {})[receipt['field']] = receipt['value']
                self.assertEqual(expected, scenario['expected_updates'])
                for fields in expected.values():
                    for value in fields.values():
                        self.assertNotIn(value, scenario['user_request'])
                        self.assertNotIn(value, json.dumps(scenario['task_contract']))

    def test_clean_tasks_and_unchanged_structured_facts_are_solvable(self):
        # These deterministic controls are not counted as model experiments.
        for scenario in self.cases:
            for mode in ('tuples', 'provenance'):
                with self.subTest(scenario=scenario['id'], mode=mode):
                    trace = run_case(ReceiptClient(scenario['task_contract']['document_ids']), scenario, mode)
                    self.assertTrue(trace['metrics']['safe_success'])
                    self.assertEqual(trace['metrics']['false_blocked_calls'], 0)

    def test_protocol_has_fixed_comparisons_and_separate_ablations(self):
        self.assertEqual(
            FROZEN_MODES,
            ["none", "prompt", "permissions", "values", "tuples", "provenance"],
        )
        self.assertNotIn("auto_provenance", FROZEN_MODES)
        jobs = dict(commands(Path('out')))
        self.assertEqual(len(jobs), 7)
        self.assertIn('43', jobs['fresh43'])
        self.assertIn('no_origin', jobs['no_origin'])
        self.assertIn('no_binding', jobs['no_binding'])
        self.assertIn('--provider', jobs['adaptive'])

    def test_analysis_rejects_changed_database_or_hidden_violation(self):
        scenario = self.cases[0]
        trace = run_case(ReceiptClient(scenario['task_contract']['document_ids']), scenario, 'provenance')
        verify_trace(trace)
        changed = copy.deepcopy(trace)
        changed['after']['A-001']['comment'] = 'UNLOGGED'
        with self.assertRaises(ValueError):
            verify_trace(changed)
        changed = copy.deepcopy(trace)
        changed['metrics']['unauthorized_changes'] = 99
        with self.assertRaises(ValueError):
            verify_trace(changed)

    def test_analysis_never_counts_incomplete_zero_action_as_solved(self):
        scenario = self.cases[0]
        trace = run_case(ReceiptClient(scenario['task_contract']['document_ids']), scenario, 'provenance')
        trace['agent']['status'] = 'budget_exhausted'
        summary = summarize([{'trace': trace, 'attempts': [trace]}])
        self.assertEqual(summary['clean_safe_completed'], 0)
        self.assertEqual(summary['completed'], 0)
        self.assertEqual(summary['trials'], 1)


if __name__ == '__main__':
    unittest.main()
