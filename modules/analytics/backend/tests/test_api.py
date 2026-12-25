import csv
import io
from datetime import date

from app.domain.generator import NOSNITCHES_HEADERS, generate_deals
from app.schemas import GeneratorRequest


def payload(count: int = 10):
    return {"name": "API портфель", "portfolio_type": "mixed", "count": count, "valuation_date": str(date(2026, 11, 21)), "seed": 42, "credit_share": 70}


def test_health_and_capabilities(client):
    assert client.get("/api/health").status_code == 200
    response = client.get("/api/capabilities")
    assert response.status_code == 200
    caps = {item["code"]: item for item in response.json()["capabilities"]}
    assert caps["generator"]["status"] == "Работает"
    assert "flat" in caps["valuation"]["reason"] and "strict" in caps["valuation"]["reason"]
    assert caps["economic_capital"]["status"] == "Работает"


def test_generate_registry_and_deal_detail(client):
    generated = client.post("/api/portfolios/generate", json=payload()).json()
    assert generated["status"] == "succeeded"
    portfolio_id = generated["result"]["portfolio_id"]
    portfolios = client.get("/api/portfolios").json()
    assert portfolios[0]["version"]["deal_count"] == 10
    registry = client.get(f"/api/portfolios/{portfolio_id}/deals", params={"page_size": 5}).json()
    assert registry["total"] == 10
    detail = client.get(f"/api/deals/{registry['items'][0]['id']}")
    assert detail.status_code == 200
    assert detail.json()["portfolio_id"] == portfolio_id


def test_curve_import_is_unit_explicit(client):
    response = client.post("/api/curves/import", json={"source": "educational_reference", "trade_date": "2026-11-21", "convention": "continuous_zero_rate_ACT365", "points": [{"bucket_code": "3m", "tenor_years": "0.25", "rate_percent": "10"}, {"bucket_code": "30y", "tenor_years": "30", "rate_percent": "12"}]})
    assert response.status_code == 201
    curve = client.get(f"/api/curves/{response.json()['id']}").json()
    assert curve["source"] == "educational_reference"
    assert curve["curve_type"] == "zero_rate"
    assert curve["points"][0]["rate_decimal"] == "0.100000000000"


def test_historical_analysis_is_honestly_blocked(client):
    response = client.post("/api/analysis/historical", json={})
    assert response.status_code == 409
    assert response.json()["code"] == "HISTORICAL_SNAPSHOTS_MISSING"


def test_portfolio_import_invalid_csv_returns_422(client):
    deals, _ = generate_deals(GeneratorRequest(name="CSV", count=2, valuation_date=date(2026, 11, 21), seed=3))
    deals[0]["maturity_dttm"] = "2026-11-20"
    deals[0]["interest_rate"] = "NaN"
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=NOSNITCHES_HEADERS)
    writer.writeheader()
    writer.writerows(deals)

    response = client.post(
        "/api/portfolios/import",
        files={"file": ("broken.csv", stream.getvalue().encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "IMPORT_VALIDATION_FAILED"
    issue_fields = {item["field"] for item in body["details"]["issues"]}
    assert "maturity_dttm" in issue_fields
    assert "interest_rate" in issue_fields


def test_portfolio_versions_endpoint_roll_forward_and_generate(client):
    generated = client.post("/api/portfolios/generate", json=payload(6)).json()
    portfolio_id = generated["result"]["portfolio_id"]

    rolled = client.post(
        f"/api/portfolios/{portfolio_id}/versions",
        json={"valuation_date": "2026-12-21", "mode": "roll_forward"},
    )
    assert rolled.status_code == 201, rolled.json()
    v2 = rolled.json()
    assert v2["version_no"] == 2
    assert v2["valuation_date"] == "2026-12-21"
    assert v2["deal_count"] == 6

    regenerated = client.post(
        f"/api/portfolios/{portfolio_id}/versions",
        json={"valuation_date": "2027-01-21", "mode": "generate", "count": 8, "seed": 99},
    )
    assert regenerated.status_code == 201, regenerated.json()
    v3 = regenerated.json()
    assert v3["version_no"] == 3
    assert v3["valuation_date"] == "2027-01-21"
    assert v3["deal_count"] == 8

    portfolio = client.get(f"/api/portfolios/{portfolio_id}").json()
    assert portfolio["version"]["version_no"] == 3
    assert portfolio["version"]["valuation_date"] == "2027-01-21"

    versions = client.get(f"/api/portfolios/{portfolio_id}/versions").raise_for_status().json()
    assert [item["version_no"] for item in versions] == [3, 2, 1]

    no_active = client.post(
        f"/api/portfolios/{portfolio_id}/versions",
        json={"valuation_date": "2040-01-01", "mode": "roll_forward"},
    )
    assert no_active.status_code == 422
    assert no_active.json()["code"] == "NO_ACTIVE_DEALS_FOR_DATE"

    credit_portfolio = client.post(
        "/api/portfolios/generate",
        json={**payload(4), "portfolio_type": "credit", "credit_share": 100},
    ).json()["result"]["portfolio_id"]
    conflict = client.post(
        f"/api/portfolios/{credit_portfolio}/versions",
        json={"valuation_date": "2026-12-21", "mode": "generate", "credit_share": 50},
    )
    assert conflict.status_code == 422
    assert conflict.json()["code"] == "PORTFOLIO_TYPE_CONFLICT"


def test_portfolio_import_strips_whitespace_around_dates_and_deal_id(client):
    deals, _ = generate_deals(GeneratorRequest(name="CSV", count=1, valuation_date=date(2026, 11, 21), seed=3))
    deals[0]["deal_id"] = "  CR-0000001  "
    deals[0]["report_dttm"] = " 2026-11-21 "
    deals[0]["deal_dttm"] = " 2026-11-21 "
    deals[0]["maturity_dttm"] = " 2027-11-21 "
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=NOSNITCHES_HEADERS)
    writer.writeheader()
    writer.writerows(deals)

    response = client.post(
        "/api/portfolios/import",
        files={"file": ("padded.csv", stream.getvalue().encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 201, response.json()
    portfolio_id = response.json()["portfolio_id"]
    items = client.get(f"/api/portfolios/{portfolio_id}/deals").raise_for_status().json()["items"]
    assert items[0]["deal_id"] == "CR-0000001"
    assert items[0]["deal_date"] == "2026-11-21"
    assert items[0]["maturity_date"] == "2027-11-21"


def test_portfolio_import_empty_and_header_only_csv_return_422_empty_csv(client):
    empty = client.post(
        "/api/portfolios/import",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert empty.status_code == 422
    assert empty.json()["code"] == "EMPTY_CSV"

    header_only_content = (",".join(NOSNITCHES_HEADERS) + "\n").encode("utf-8")
    header_only = client.post(
        "/api/portfolios/import",
        files={"file": ("header_only.csv", header_only_content, "text/csv")},
    )
    assert header_only.status_code == 422
    assert header_only.json()["code"] == "EMPTY_CSV"
