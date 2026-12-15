"""Compare a cfgen cashflow.csv with normalized official 60-deal events.

A mismatch is evidence to investigate, not proof that either implementation is wrong.
Only event types included in the golden file are compared.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

PAYMENT_TYPES = {'interest_payment', 'principal_payment', 'close_payment',
                 'prepayment', 'sub_payment', 'repricing', 'sub_repricing'}


def load(path: Path) -> list[dict]:
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def index(rows: list[dict], *, mode: str = 'economic') -> dict[tuple, list[Decimal]]:
    values = defaultdict(list)
    for r in rows:
        typ = r['payment_type']
        if typ not in PAYMENT_TYPES:
            continue
        if mode == 'economic':
            if typ in {'repricing', 'sub_repricing'}:
                continue  # non-cash technical events: compare separately in strict mode
            if typ in {'principal_payment', 'close_payment', 'prepayment'}:
                typ = 'principal'
            elif typ == 'sub_payment':
                typ = 'subsidy'
            else:
                typ = 'interest'
        key = (r['deal_id'], r['payment_dttm'], typ,
               r.get('stream') or ('sub' if r['payment_type'].startswith('sub_') else 'client'))
        val = Decimal(r['amount'])
        if not val.is_finite(): raise ValueError(f'Invalid amount at {key}')
        values[key].append(val)
    for key, entries in values.items():
        if mode == 'economic':
            values[key] = [sum(entries, Decimal('0'))]
        else:
            entries.sort()
    return dict(values)


def compare(expected: list[dict], actual: list[dict], tolerance: Decimal = Decimal('0.01'), *, mode: str = 'economic') -> dict:
    if tolerance < 0: raise ValueError('Tolerance must be non-negative')
    if mode not in ('economic', 'strict'): raise ValueError('mode must be economic or strict')
    e = index(expected, mode=mode); a = index(actual, mode=mode)
    missing, extra, mismatches = [], [], []
    for key in sorted(set(e) | set(a)):
        x, y = e.get(key, []), a.get(key, [])
        if not x:
            extra.append({'key': key, 'actual': [str(z) for z in y]})
        elif not y:
            missing.append({'key': key, 'expected': [str(z) for z in x]})
        elif len(x) != len(y):
            mismatches.append({'key': key, 'reason': 'different number of events',
                               'expected': [str(z) for z in x], 'actual': [str(z) for z in y]})
        else:
            for v, w in zip(x, y):
                if abs(v - w) > tolerance:
                    mismatches.append({'key': key, 'expected': str(v), 'actual': str(w),
                                       'difference': str(w - v)})
    return {
        'passed': not (missing or extra or mismatches), 'comparison_mode': mode,
        'expected_event_count': sum(map(len, e.values())),
        'actual_event_count': sum(map(len, a.values())),
        'missing_events': len(missing), 'unexpected_events': len(extra),
        'different_amounts_or_multiplicity': len(mismatches),
        'missing_sample': missing[:20], 'extra_sample': extra[:20],
        'mismatch_sample': mismatches[:40], 'tolerance': str(tolerance),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description='Check cfgen cashflows against official reference')
    parser.add_argument('--golden', type=Path, default=Path('reference/out/golden_events.csv'))
    parser.add_argument('--actual', required=True, type=Path)
    parser.add_argument('--tolerance', default='0.01')
    parser.add_argument('--mode', choices=['economic','strict'], default='economic')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--exclude-unsupported', action='store_true',
                        help='Exclude deals with critical unmapped source fields')
    parser.add_argument('--manual-review', type=Path, default=Path('reference/out/manual_review.csv'))
    args = parser.parse_args()
    expected, actual = load(args.golden), load(args.actual)
    excluded = set()
    if args.exclude_unsupported:
        excluded = {r['deal_id'] for r in load(args.manual_review)}
        expected = [r for r in expected if r['deal_id'] not in excluded]
        actual = [r for r in actual if r['deal_id'] not in excluded]
    result = compare(expected, actual, Decimal(args.tolerance), mode=args.mode)
    result['excluded_unsupported_deals'] = sorted(excluded)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding='utf-8')
    print(text)
    raise SystemExit(0 if result['passed'] else 1)


if __name__ == '__main__':
    main()
