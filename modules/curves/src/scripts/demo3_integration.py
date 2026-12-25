import argparse
import csv
import io
import json
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def request(base, path, *, method='GET', params=None, csv_response=False):
    url = base.rstrip('/') + path
    if params:
        url += '?' + urlencode(params)
    req = Request(url, method=method, headers={'Accept': 'text/csv' if csv_response else 'application/json'})
    try:
        with urlopen(req, timeout=90) as response:
            raw = response.read()
    except HTTPError as exc:
        body = exc.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'HTTP {exc.code}: {url}\n{body}') from exc
    except URLError as exc:
        raise RuntimeError(f'Cannot connect to {url}: {exc.reason}') from exc
    return raw if csv_response else json.loads(raw.decode('utf-8'))


def check_csv(raw, expected, *, label):
    text = raw.decode('utf-8-sig')
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise RuntimeError(f'{label}: CSV contains no data rows')
    columns = list(rows[0])
    if columns != expected:
        raise RuntimeError(f'{label}: unexpected columns: {columns!r}')
    return rows


def main():
    parser = argparse.ArgumentParser(description='MOEX -> DB -> curves -> CSV demo via QuantumTeam API')
    parser.add_argument('--url', default='http://localhost:8000', help='FastAPI base URL')
    parser.add_argument('--date', help='MOEX trading date YYYY-MM-DD; omit for latest available')
    parser.add_argument('--output', default='demo_output', help='Output directory')
    args = parser.parse_args()
    if args.date:
        from datetime import date
        try:
            date.fromisoformat(args.date)
        except ValueError:
            parser.error('--date must be YYYY-MM-DD')

    print('[1/4] MOEX request and curve calculation...')
    params = {'trade_date': args.date} if args.date else None
    snapshot = request(args.url, '/api/v1/curves/calculate', method='POST', params=params)
    snapshot_id = snapshot['id']
    if snapshot['status'] != 'built':
        raise RuntimeError(f'Snapshot {snapshot_id} is not built: {snapshot["status"]}')
    print(f'  snapshot_id={snapshot_id}, trade_date={snapshot["trade_date"]}, status={snapshot["status"]}')

    print('[2/4] Verify base curve...')
    base = request(args.url, f'/api/v1/curves/{snapshot_id}/base')
    if not base:
        raise RuntimeError('Base curve is empty')
    print(f'  base points: {len(base)}; first point: {base[0]}')

    print('[3/4] List scenarios...')
    scenarios = request(args.url, '/api/v1/scenarios')
    active = [s['code'] for s in scenarios if s.get('is_active', True)]
    print('  active scenarios:', ', '.join(active) if active else '(none)')

    
    print('[4/4] Export real MOEX curves on actual tenors...')
    moex = request(
        args.url,
        f'/api/v1/exports/curves/{snapshot_id}/moex.csv',
        csv_response=True,
    )
    moex_rows = check_csv(
        moex,
        ['trade_date', 'scenario', 'tenor_years', 'rate'],
        label='MOEX term curve',
    )

    term_base = [
        row for row in moex_rows
        if row['scenario'] == 'base'
    ]
    if not term_base:
        raise RuntimeError('MOEX term curve has no base points')

    print(f'  term curve rows: {len(moex_rows)}')
    print(f'  base term points: {len(term_base)}')

    print('  Export bucket curves...')
    buckets = request(
        args.url,
        f'/api/v1/exports/curves/{snapshot_id}/buckets.csv',
        csv_response=True,
    )
    bucket_rows = check_csv(
        buckets,
        [
            'trade_date',
            'scenario',
            'bucket_code',
            'tenor_years',
            'rate',
        ],
        label='Bucket curves',
    )

    bucket_base = [
        row for row in bucket_rows
        if row['scenario'] == 'base'
    ]
    if len(bucket_base) != len(base):
        raise RuntimeError(
            'Base bucket count differs between API and CSV: '
            f'{len(base)} vs {len(bucket_base)}'
        )

    print(f'  bucket curve rows: {len(bucket_rows)}')
    print(f'  base bucket points: {len(bucket_base)}')

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)

    moex_path = out / f'moex_curves_{snapshot_id}.csv'
    buckets_path = out / f'buckets_{snapshot_id}.csv'

    moex_path.write_bytes(moex)
    buckets_path.write_bytes(buckets)

    print(f'  MOEX CSV: {moex_path} ({len(moex_rows)} rows)')
    print(
        f'  Buckets CSV: {buckets_path} '
        f'({len(bucket_rows)} rows)'
    )

    print('SUCCESS: MOEX market curve exports validated. No CBKEY1M forecast is synthesized.')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, KeyError, ValueError, UnicodeError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(1)
