#!/usr/bin/env python3
"""Read-only HTTP smoke-test for a running Risq stack (no live MOEX dependency)."""
from __future__ import annotations
import argparse
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

CHECKS = [
    ('React application', '/', 'html'),
    ('Analytics API', '/api/health', 'json'),
    ('Analytics capabilities', '/api/capabilities', 'json'),
    ('Quantum scenarios', '/api/v1/scenarios', 'json'),
    ('Quantum editor', '/quantum/curves-ui.html', 'html'),
    ('Quantum assistant script', '/assistant.js', 'javascript'),
    ('Quantum assistant stylesheet', '/assistant-drawer.css', 'css'),
]


def main() -> None:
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
                elif expected == 'html':
                    if b'<html' not in body.lower() and b'<!doctype html' not in body.lower():
                        raise RuntimeError('Not an HTML document')
                elif expected == 'javascript' and 'javascript' not in mime:
                    raise RuntimeError(f'Unexpected Content-Type {mime}')
                elif expected == 'css' and 'css' not in mime:
                    raise RuntimeError(f'Unexpected Content-Type {mime}')
                print(f'OK   {title}: {path}')
        except (HTTPError, URLError, RuntimeError, ValueError, json.JSONDecodeError) as e:
            print(f'FAIL {title}: {path}: {e}')
            failed = True
    if failed:
        raise SystemExit(1)
    print('HTTP smoke checks passed (financial calculations have NOT been validated).')


if __name__ == '__main__':
    main()
