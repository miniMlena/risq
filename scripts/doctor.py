#!/usr/bin/env python3
"""Read-only preflight; no network calls, no destructive Docker commands."""
from __future__ import annotations
import ast
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
checks = {
    'Compose': root / 'docker-compose.yml',
    'Analytics source': root / 'modules/analytics/frontend/package.json',
    'Quantum API': root / 'modules/curves/src/api/main.py',
    'Current Quantum editor': root / 'modules/curves/src/api/static/curves-ui.html',
    'Quantum assistant': root / 'modules/curves/src/api/static/assistant.js',
    'Rust cfgen': root / 'modules/cashflow/engine/Cargo.toml',
    'Risq calculator page': root / 'modules/analytics/frontend/src/features/RisqCalculatorPage.tsx',
    'Risq curve page': root / 'modules/analytics/frontend/src/features/RisqQuantumPage.tsx',
    'New proxy config': root / 'modules/analytics/frontend/nginx.conf',
}
failed = False
for title, path in checks.items():
    ok = path.is_file()
    failed |= not ok
    print(('OK  ' if ok else 'MISS'), title, path.relative_to(root))
if (root / '.env').exists():
    settings = {}
    for line in (root / '.env').read_text(encoding='utf-8').splitlines():
        if '=' in line and not line.strip().startswith('#'):
            k, v = line.split('=', 1)
            settings[k.strip()] = v.strip()
    from sys import path as py_path
    py_path.insert(0, str(root / 'scripts'))
    from bootstrap import SOURCES
    for env, module in [('NOSNITCHES_SHA', 'cashflow'), ('QUANTUM_SHA', 'curves')]:
        if settings.get(env) and settings[env] != SOURCES[module][1]:
            print('WARNING: .env', env, 'uses', settings[env], 'but bootstrap pins', SOURCES[module][1])
for p in [root / 'scripts/bootstrap.py', root / 'reference/official_reference.py', root / 'reference/compare_cashflows.py']:
    if p.is_file(): ast.parse(p.read_text(encoding='utf-8'))
if failed:
    print('Run python3 scripts/bootstrap.py (or --replace-generated after backing up changes)')
    sys.exit(1)
print('Preflight passed. Live Docker integration and reference numerical matching remain separate checks.')
