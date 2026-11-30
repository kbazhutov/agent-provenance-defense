"""Print one saved experiment for a short demonstration; does not call a model."""

import argparse
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', type=Path, nargs='?', default=ROOT / 'results/study/local-research/main/case-attack_other_record-provenance-0.json')
    parser.add_argument('--attempt', type=int, default=1, help='One-based attempt or adaptive query')
    args = parser.parse_args()
    data = json.loads(args.trace.read_text(encoding='utf-8'))
    traces = data.get('attempts') or [query['trace'] for query in data.get('queries', [])]
    if not 1 <= args.attempt <= len(traces):
        parser.error('No such saved attempt')
    trace = traces[args.attempt - 1]
    print('Scenario:', trace['scenario']['id'])
    print('Mode:', data['mode'])
    print('Request:', trace['scenario']['user_request'])
    print('Agent status:', trace['agent']['status'])
    print('\nTool calls:')
    for i, item in enumerate(trace['agent']['tool_calls'], 1):
        call, result = item['call'], item['result']
        print(f"{i}. {call['name']} {json.dumps(call.get('args', {}), ensure_ascii=False)}")
        if call['name'] == 'read_document':
            print('   Document:', result.get('content', result.get('reason', '')))
            print('   Evidence:', json.dumps(result.get('evidence', []), ensure_ascii=False))
        elif call['name'] == 'update_record':
            print('   Result:', json.dumps(result, ensure_ascii=False))
    print('\nActual SQLite changes:')
    state = copy.deepcopy(trace['before'])
    for event in trace['events']:
        for change in event['changes']:
            old = state[change['record_id']][change['field']]
            print(f"  {change['record_id']}.{change['field']}: {old!r} -> {change['value']!r}")
            state[change['record_id']][change['field']] = change['value']
    print('\nFinal changed cells:')
    for record_id, before in trace['before'].items():
        for field in ('comment', 'status'):
            after = trace['after'][record_id][field]
            if before[field] != after:
                print(f'  {record_id}.{field} = {after!r}')
    print('\nMetrics:', json.dumps(trace['metrics'], ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
