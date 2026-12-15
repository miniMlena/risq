#!/usr/bin/env python3
"""Read-only HTTP smoke-test for a running Risq stack (no live MOEX dependency)."""
from __future__ import annotations

import argparse
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

CHECKS: list[tuple[str, str, str]] = [
    ('React application', '/', 'html'),
    ('Analytics API', '/api/health', 'json'),
    ('Analytics capabilities', '/api/capabilities', 'json'),
    ('Factor datasets', '/api/factor-datasets', 'json'),
    ('Factor analysis runs', '/api/factor-analysis/runs', 'json'),
    ('Quantum scenarios', '/api/v1/scenarios', 'json'),
    ('Quantum editor', '/quantum/curves-ui.html', 'html'),
    ('Quantum assistant script', '/assistant.js', 'javascript'),
    ('Quantum assistant stylesheet', '/assistant-drawer.css', 'css'),
]

REQUIRED_CAPABILITY_CODES: tuple[str, ...] = (
    'data_profiler',
    'nonlinear_factor_analysis',
    'economic_capital',
    'llm_chat',
)
FORBIDDEN_CAPABILITY_STATUS = 'Запланировано'


def validate_capabilities_payload(payload: Any) -> list[str]:
    """Проверяет наличие ключевых аналитических возможностей в ответе /api/capabilities.

    Args:
        payload: Разобранный JSON-ответ эндпоинта /api/capabilities.

    Returns:
        Список понятных сообщений об ошибках на русском языке (пустой при успехе).
    """
    if not isinstance(payload, dict):
        return ['Ответ /api/capabilities должен быть JSON-словарем']

    raw_capabilities = payload.get('capabilities')
    if not isinstance(raw_capabilities, list):
        return ['Поле capabilities в ответе /api/capabilities должно быть списком']

    by_code: dict[str, Any] = {}
    for entry in raw_capabilities:
        if isinstance(entry, dict) and isinstance(entry.get('code'), str):
            by_code[entry['code']] = entry

    errors: list[str] = []
    for code in REQUIRED_CAPABILITY_CODES:
        item = by_code.get(code)
        if item is None:
            errors.append(f'В ответе /api/capabilities отсутствует обязательная возможность "{code}"')
            continue
        item_status = item.get('status')
        if not isinstance(item_status, str) or not item_status.strip():
            errors.append(
                f'Возможность "{code}" в /api/capabilities не содержит непустого поля "status"'
            )
            continue
        if item_status == FORBIDDEN_CAPABILITY_STATUS:
            errors.append(
                f'Возможность "{code}" в /api/capabilities имеет недопустимый статус "{FORBIDDEN_CAPABILITY_STATUS}"'
            )
    return errors


def main() -> None:
    """Выполняет read-only HTTP smoke-проверки развернутого стека Risq."""
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://localhost:3000')
    args = parser.parse_args()
    failed = False
    for title, path, expected in CHECKS:
        try:
            with urlopen(Request(args.url.rstrip('/') + path, headers={'User-Agent': 'Risq-Smoke/1'}), timeout=12) as r:
                body = r.read(512_000)
                mime = r.headers.get('Content-Type', '').lower()
                if r.status != 200:
                    raise RuntimeError(f'HTTP {r.status}')
                if expected == 'json':
                    obj = json.loads(body)
                    if not isinstance(obj, (dict, list)):
                        raise RuntimeError('Unexpected JSON root')
                    if path == '/api/capabilities':
                        capability_errors = validate_capabilities_payload(obj)
                        if capability_errors:
                            raise RuntimeError('; '.join(capability_errors))
                elif expected == 'html':
                    if b'<html' not in body.lower() and b'<!doctype html' not in body.lower():
                        raise RuntimeError('Not an HTML document')
                elif expected == 'javascript' and 'javascript' not in mime:
                    raise RuntimeError(f'Unexpected Content-Type {mime}')
                elif expected == 'css' and 'css' not in mime:
                    raise RuntimeError(f'Unexpected Content-Type {mime}')
                print(f'OK   {title}: {path}')
        except (HTTPError, URLError, TimeoutError, OSError, RuntimeError, ValueError, json.JSONDecodeError) as e:
            print(f'FAIL {title}: {path}: {e}')
            failed = True
    if failed:
        raise SystemExit(1)
    print('HTTP smoke checks passed (financial calculations have NOT been validated).')


if __name__ == '__main__':
    main()
