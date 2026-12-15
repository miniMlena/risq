"""Offline static checks that prevent regressions in upstream service wiring."""
from pathlib import Path
import ast
import re

ROOT = Path(__file__).resolve().parents[1]


def test_upstream_pins_match_environment_and_compose():
    src = (ROOT / 'scripts/bootstrap.py').read_text(encoding='utf-8')
    tree = ast.parse(src)
    assignments = [node for node in tree.body if isinstance(node, ast.Assign) and any(getattr(t, 'id', '') == 'SOURCES' for t in node.targets)]
    pins = ast.literal_eval(assignments[0].value)
    env = dict(line.split('=', 1) for line in (ROOT / '.env.example').read_text().splitlines() if '=' in line and not line.startswith('#'))
    assert env['QUANTUM_SHA'] == pins['curves'][1]
    assert env['NOSNITCHES_SHA'] == pins['cashflow'][1]
    compose = (ROOT / 'docker-compose.yml').read_text()
    assert pins['curves'][1] in compose and pins['cashflow'][1] in compose


def test_native_quantum_editor_and_proxy_not_stripped():
    src = (ROOT / 'scripts/bootstrap.py').read_text(encoding='utf-8')
    assert 'def patch_curves_ui' not in src
    assert 'patch_curves_ui()' not in src
    nginx = (ROOT / 'overlays/frontend/nginx.conf').read_text(encoding='utf-8')
    assert 'assistant(-drawer)?' in nginx
    assert 'location /api/v1/' in nginx
    assert 'location /api/' in nginx


def test_expert_data_ignored_by_default():
    ignores = (ROOT / '.gitignore').read_text(encoding='utf-8')
    assert 'reference/fixtures/' in ignores
    assert 'reference/out/' in ignores


def test_smoke_checks_include_assistant():
    text = (ROOT / 'scripts/smoke.py').read_text()
    assert '/assistant.js' in text
    assert '/assistant-drawer.css' in text
