"""E2E: CSV-экспорт кривых через API и через ссылки на странице."""
import csv
import io

import pytest

pytestmark = pytest.mark.e2e


def _snapshot_id(api_client) -> int:
    response = api_client.post("/api/v1/curves/calculate")
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_moex_csv_export(api_client):
    snapshot_id = _snapshot_id(api_client)
    response = api_client.get(f"/api/v1/exports/curves/{snapshot_id}/moex.csv")
    assert response.status_code == 200
    assert "text/csv" in response.headers["content-type"]
    assert f'moex_curves_{snapshot_id}.csv' in response.headers["content-disposition"]

    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert rows, "CSV пуст"
    assert set(rows[0].keys()) == {"trade_date", "scenario", "tenor_years", "rate"}
    # 7 сценариев (base + 6 Basel) x 19 точек.
    assert len(rows) == 7 * 19
    assert max(float(r["tenor_years"]) for r in rows) == 30.0
    assert {r["trade_date"] for r in rows} == {"2026-08-31"}


def test_buckets_csv_export(api_client):
    snapshot_id = _snapshot_id(api_client)
    response = api_client.get(f"/api/v1/exports/curves/{snapshot_id}/buckets.csv")
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert rows[0].keys() >= {"trade_date", "scenario", "bucket_code", "tenor_years", "rate"}
    # Бакеты дисконтирования заканчиваются на 25 годах.
    assert max(float(r["tenor_years"]) for r in rows) == 25.0


def test_export_links_on_page(page, api_client, e2e_server):
    snapshot_id = _snapshot_id(api_client)
    page.goto(f"{e2e_server}/curves-ui.html")
    page.locator("#history").select_option(str(snapshot_id))
    page.locator("#open").click()
    page.locator("#chart svg").wait_for(state="visible", timeout=15000)

    links = page.locator("#downloads a")
    assert links.count() == 2
    hrefs = [links.nth(i).get_attribute("href") for i in range(2)]
    assert any(href.endswith("/moex.csv") for href in hrefs)
    assert any(href.endswith("/buckets.csv") for href in hrefs)
