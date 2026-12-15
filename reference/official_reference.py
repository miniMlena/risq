"""Convert and inspect the official 2026-12 CSV golden archive.

No financial assumptions: preserve event values, convert only dates/CSV syntax,
flag all semantically unsupported source columns for review.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import zipfile
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

# Exact existing input contract of nosnitches-cashflow (48 fields plus optional prepayment).
CFGEN_HEADERS = (
    'report_dttm discriminator deal_id currency_id start_principal_amt current_principal_amt '
    'deal_dttm maturity_dttm rate_type_cd interest_rate base_indicator_rate base_indicator '
    'interest_payment_rule_start_dttm interest_payment_rule_period_cd interest_payment_rule_day_num '
    'day_convention_cd regular_payment_rule_start_dttm regular_payment_rule_period_cd '
    'regular_payment_rule_day_num repricing_rule_start_dttm repricing_rule_period_cd '
    'repricing_rule_day_num accrued_interest product behavior_model_cd interest_payment '
    'principal_payment repricing_dttm_schedule repricing_dttm_rate_schedule '
    'repricing_dttm_rate_schedule_fixed cap_limit_interest_rate floor_limit_interest_rate '
    'sub_rate_type_cd sub_interest_rate sub_float_indicator sub_payment_rule_period_cd '
    'sub_payment_rule_day_num sub_payment_rule_start_dttm sub_repricing_rule_start_dttm '
    'sub_repricing_rule_period_cd sub_repricing_rule_day_num sub_cap_limit_interest_rate '
    'sub_floor_limit_interest_rate sub_coeff_index deal_report_dttm '
    'sub_repricing_rule_first_event_flg indicator_lag_cd sub_indicator_lag_cd'
).split()
DATE_COLS = {
    'report_dttm', 'deal_dttm', 'maturity_dttm', 'deal_report_dttm',
    'interest_payment_rule_start_dttm', 'regular_payment_rule_start_dttm',
    'repricing_rule_start_dttm', 'sub_payment_rule_start_dttm',
    'sub_repricing_rule_start_dttm',
}
PAYMENT_TYPES = {'interest_payment', 'principal_payment', 'close_payment',
                 'prepayment', 'sub_payment', 'repricing', 'sub_repricing'}
# Meaning of these populated source fields is NOT representable in the 48-field input.
CRITICAL_UNMAPPED = {
    'capitalization_flg', 'current_period_interest_rate',
    'current_period_base_indicator_rate', 'coeff_index',
    'behavior_model_params', 'repricing_rule_first_event_flg',
}
GOLDEN_FIELDS = ['deal_id', 'payment_dttm', 'payment_type', 'stream', 'amount',
                 'source_order', 'source_row', 'balance_before', 'balance_after']


def iso_date(value: str) -> str:
    value = value.strip()
    if not value:
        return ''
    for fmt in ('%d.%m.%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f'Unsupported date: {value!r}')


def read_archive(archive: Path) -> tuple[list[dict], list[dict]]:
    """Find source and result by required headers, independent of ZIP filename encoding."""
    deals = events = None
    with zipfile.ZipFile(archive) as z:
        for entry in z.infolist():
            if entry.is_dir() or not entry.filename.lower().endswith('.csv'):
                continue
            content = z.read(entry).decode('utf-8-sig')
            reader = csv.DictReader(io.StringIO(content), delimiter=';')
            fields = set(reader.fieldnames or ())
            if {'deal_id', 'report_dttm', 'discriminator', 'current_principal_amt'} <= fields:
                if deals is not None: raise ValueError('Multiple deal files in archive')
                deals = list(reader)
            elif {'deal_id', 'payment_dttm', 'payment_type', 'payment_amt'} <= fields:
                if events is not None: raise ValueError('Multiple output files in archive')
                events = list(reader)
    if deals is None or events is None:
        raise ValueError('Archive must contain both 63-field deal and 176-field event CSV files')
    return deals, events


def convert_deals(deals: list[dict]) -> tuple[list[dict], list[dict], dict]:
    converted, risks = [], []
    all_cols = set(deals[0]) if deals else set()
    absent = sorted(set(CFGEN_HEADERS) - all_cols)
    if absent not in (['product'], []):
        raise ValueError(f'Unexpected missing contract columns: {absent}')
    counts = Counter()
    for row in deals:
        output = {field: row.get(field, '') or '' for field in CFGEN_HEADERS}
        for key in DATE_COLS:
            output[key] = iso_date(output[key])
        converted.append(output)
        for key in sorted(all_cols - set(CFGEN_HEADERS)):
            if (row.get(key) or '').strip():
                counts[key] += 1
                if key in CRITICAL_UNMAPPED:
                    risks.append({'deal_id': row['deal_id'], 'source_column': key,
                                  'value': row[key], 'severity': 'manual_review_required'})
    if len({r['deal_id'] for r in converted}) != len(converted):
        raise ValueError('Duplicate deal IDs')
    return converted, risks, {'unmapped_populated_columns': dict(counts),
                              'critical_unmapped_deal_count': len({r['deal_id'] for r in risks}),
                              'critical_unmapped_rows': len(risks)}


def convert_events(events: list[dict]) -> tuple[list[dict], Counter]:
    output = []
    excluded = Counter()
    for row_no, row in enumerate(events, 2):
        typ = row['payment_type'].strip()
        if typ not in PAYMENT_TYPES:
            excluded[typ] += 1
            continue
        amount = row['payment_amt'].strip()
        if not amount:
            raise ValueError(f'Missing payment_amt at input row {row_no}, type {typ}')
        try:
            value = Decimal(amount)
        except InvalidOperation as exc:
            raise ValueError(f'Invalid payment amount at row {row_no}: {amount}') from exc
        if not value.is_finite():
            raise ValueError(f'Non-finite amount at row {row_no}')
        output.append({
            'deal_id': row['deal_id'], 'payment_dttm': iso_date(row['payment_dttm']),
            'payment_type': typ, 'stream': 'sub' if typ.startswith('sub_') else 'client',
            'amount': str(value), 'source_order': row.get('payment_type_order_num', ''),
            'source_row': row_no, 'balance_before': row.get('in_principal_amt', ''),
            'balance_after': row.get('out_principal_amt', ''),
        })
    return output, excluded


def csv_write(path: Path, fields: list[str], rows: list[dict]) -> None:
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def prepare(archive: Path, destination: Path) -> dict:
    deals, events = read_archive(archive)
    normalized_deals, risks, stats = convert_deals(deals)
    normalized_events, excluded = convert_events(events)
    destination.mkdir(parents=True, exist_ok=True)
    csv_write(destination / 'deals_cfgen.csv', CFGEN_HEADERS, normalized_deals)
    csv_write(destination / 'golden_events.csv', GOLDEN_FIELDS, normalized_events)
    csv_write(destination / 'manual_review.csv', ['deal_id', 'source_column', 'value', 'severity'], risks)
    profile = {
        'source_deals': len(deals), 'source_events': len(events),
        'compared_payment_events': len(normalized_events), 'excluded_pseudo_events': dict(excluded),
        'discriminators': dict(Counter(r['discriminator'] for r in deals)),
        'rate_types': dict(Counter(r['rate_type_cd'] for r in deals)),
        'subsidized_deals': sum(bool(r.get('sub_rate_type_cd')) for r in deals),
        'dates': sorted({r['report_dttm'] for r in normalized_deals}), **stats,
        'notes': [
            'Reference payments are NOT a complete valuation benchmark: pv_amt and pv_discount_amt are empty.',
            'Source time_bucket_end events have no direct match in cfgen and are excluded.',
            'Critical unmapped source fields require explicit financial-methodology decisions.',
            'Excel 63-column input uses DD.MM.YYYY; cfgen-compatible file uses YYYY-MM-DD.',
        ],
    }
    (destination / 'profile.json').write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding='utf-8')
    return profile


def main() -> None:
    parser = argparse.ArgumentParser(description='Normalize official 60-deal reference ZIP to cfgen contract')
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output', '-o', type=Path, default=Path('reference/out'))
    args = parser.parse_args()
    print(json.dumps(prepare(args.archive, args.output), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
