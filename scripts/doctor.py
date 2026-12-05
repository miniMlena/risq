#!/usr/bin/env python3
"""Offline preflight for the Risq umbrella repository."""
from pathlib import Path
import ast
import sys

root = Path(__file__).resolve().parents[1]
checks = {
    'Docker Compose manifest': root / 'docker-compose.yml',
    'Analytics checkout': root / 'modules/analytics/frontend/package.json',
    'Curve API checkout': root / 'modules/curves/src/api/main.py',
    'Rust engine checkout': root / 'modules/cashflow/engine/Cargo.toml',
    'Risq calculator page': root / 'modules/analytics/frontend/src/features/RisqCalculatorPage.tsx',
    'Risq MOEX editor': root / 'modules/analytics/frontend/src/features/RisqQuantumPage.tsx',
    'Risq brand theme': root / 'modules/analytics/frontend/src/risq-theme.css',
}
failed = False
for name, path in checks.items():
    yes = path.is_file()
    print(('OK  ' if yes else 'MISS'), name, f'({path.relative_to(root)})')
    failed |= not yes
for file in [root / 'scripts/bootstrap.py', root / 'reference/annuity.py']:
    ast.parse(file.read_text('utf-8'))
if failed:
    print('Run: python3 scripts/bootstrap.py')
    sys.exit(1)
print('Preflight passed. Docker build and upstream numerical regression must still be tested.')
