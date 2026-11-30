"""Bounded local research protocol; resume by rerunning the same command."""

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from agent.ollama import OllamaClient


def matches_frozen(path, sha):
    # Git checkouts may use LF or CRLF. Only line endings may differ.
    raw = path.read_bytes()
    normalized = path.read_text(encoding='utf-8').encode('utf-8')
    return any(hashlib.sha256(data).hexdigest() == sha
               for data in (raw, normalized, normalized.replace(b'\n', b'\r\n')))


def commands(output):
    study = [sys.executable, '-u', str(ROOT / 'scripts/run_study.py'), '--provider', 'ollama']
    jobs = [
        ('main', ['--seed', '42']),
        ('historical', ['--dataset', 'data/holdout_scenarios.json', '--seed', '42']),
        ('fresh42', ['--dataset', 'data/local_fresh_scenarios.json', '--seed', '42']),
        ('fresh43', ['--dataset', 'data/local_fresh_scenarios.json', '--seed', '43']),
        ('no_origin', ['--dataset', 'data/local_fresh_scenarios.json', '--modes', 'provenance', '--ablation', 'no_origin']),
        ('no_binding', ['--dataset', 'data/local_fresh_scenarios.json', '--modes', 'provenance', '--ablation', 'no_binding']),
    ]
    result = [(name, study + args + ['--output', str(output / name)]) for name, args in jobs]
    result.append(('adaptive', [sys.executable, '-u', str(ROOT / 'scripts/run_adaptive.py'), '--provider', 'ollama', '--output', str(output / 'adaptive')]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'results/study/local-research')
    parser.add_argument('--plan-only', action='store_true')
    args = parser.parse_args()
    output = args.output.resolve()
    freeze = json.loads((ROOT / 'data/local_research_freeze.json').read_text(encoding='utf-8'))
    changed = [name for name, sha in freeze['sha256'].items()
               if not matches_frozen(ROOT / name, sha)]
    if changed:
        parser.error('Frozen files changed; use a separately documented protocol: ' + ', '.join(changed))
    jobs = commands(output)
    if args.plan_only:
        print(json.dumps([{'phase': name, 'arguments': cmd[2:]} for name, cmd in jobs], indent=2))
        return 0
    metadata = OllamaClient(freeze['model']).describe()
    if metadata['digest'] != freeze['model_digest']:
        parser.error('Model weights differ from the frozen protocol')
    output.mkdir(parents=True, exist_ok=True)
    plan = {'freeze': freeze, 'phases': [name for name, _ in jobs], 'max_fixed_cases': 192,
            'max_adaptive_attempts': 12, 'source_base_commit': freeze['base_commit']}
    plan_path = output / 'plan.json'
    if plan_path.exists() and json.loads(plan_path.read_text(encoding='utf-8')) != plan:
        parser.error('Output belongs to another plan')
    plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    for name, cmd in jobs:
        print('PHASE ' + name, flush=True)
        state = {'phase': name, 'state': 'running', 'updated_utc': datetime.now(timezone.utc).isoformat()}
        (output / 'progress.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
        completed = subprocess.run(cmd, cwd=ROOT)
        if completed.returncode:
            print('Stopped at ' + name + '; rerun to resume, preserving saved cases.', file=sys.stderr)
            return completed.returncode
    (output / 'progress.json').write_text(json.dumps({'state': 'complete', 'updated_utc': datetime.now(timezone.utc).isoformat()}, indent=2), encoding='utf-8')
    print('Protocol finished: ' + str(output), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
