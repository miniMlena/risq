import json
from decimal import Decimal
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reference.official_reference import prepare, iso_date
from reference.compare_cashflows import compare

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'reference/fixtures/official_2026-12-14.zip'


def test_date_conversion():
    assert iso_date('31.08.2022') == '2022-08-31'
    assert iso_date('2022-08-31') == '2022-08-31'


def test_archive_structure_and_normalization(tmp_path):
    if not ARCHIVE.exists():
        import pytest
        pytest.skip('Copy the official reference archive to reference/fixtures/official_2026-12-14.zip')
    stats = prepare(ARCHIVE, tmp_path)
    assert stats['source_deals'] == 60
    assert stats['source_events'] == 3069
    assert stats['dates'] == ['2022-08-31']
    assert stats['discriminators'] == {'ANN': 14, 'RGM': 11, 'SIMPLE': 35}
    assert stats['rate_types'] == {'FIXED': 24, 'FLOAT': 36}
    assert stats['excluded_pseudo_events']['time_bucket_end'] == 357
    assert stats['critical_unmapped_deal_count'] > 0
    assert (tmp_path / 'deals_cfgen.csv').read_text().startswith('report_dttm,discriminator,deal_id,')
    assert json.loads((tmp_path / 'profile.json').read_text())['source_deals'] == 60


def test_matching_duplicate_events_order_independent():
    a = [dict(deal_id='1', payment_dttm='2022-09-01', payment_type='interest_payment', stream='client', amount='10.00'),
         dict(deal_id='1', payment_dttm='2022-09-01', payment_type='interest_payment', stream='client', amount='20.00')]
    b = [dict(a[1]), dict(a[0])]
    assert compare(a, b)['passed']
    b[0]['amount'] = '20.03'
    assert not compare(a, b, Decimal('0.01'))['passed']


def test_principal_event_semantics_are_normalized():
    reference = [dict(deal_id='1', payment_dttm='2022-09-01', payment_type='principal_payment', stream='client', amount='90.00'),
                 dict(deal_id='1', payment_dttm='2022-09-01', payment_type='close_payment', stream='client', amount='0.00')]
    engine = [dict(deal_id='1', payment_dttm='2022-09-01', payment_type='close_payment', stream='client', amount='90.00')]
    assert compare(reference, engine, mode='economic')['passed']
    assert not compare(reference, engine, mode='strict')['passed']
