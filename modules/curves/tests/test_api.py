import importlib.util
from datetime import date
import unittest
from unittest.mock import patch

from test_curve_pipeline import moex_params

HAS_DEPS = all(
    importlib.util.find_spec(m) for m in ("fastapi", "httpx", "psycopg", "redis", "rq", "sqlalchemy")
)

if HAS_DEPS:
    import httpx
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from api.deps import get_db
    from api.main import app
    from db.models.base import Base
    from db.repositories import portfolio_repo

FETCH = "services.curve_pipeline.fetch_curve_from_moex"


@unittest.skipUnless(HAS_DEPS, "нужны зависимости API")
class ApiTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        session_factory = sessionmaker(bind=engine, expire_on_commit=False)
        self.session_factory = session_factory

        def override_db():
            with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def calculate(self):
        with patch(FETCH, return_value=moex_params()):
            return self.client.post("/api/v1/curves/calculate")

    def test_page_is_served(self):
        for path, text in (("/", "Построить кривые"), ("/index.html", "assistant-toggle"),
                           ("/curves-ui.html", "assistant-dialog"),
                           ("/curves-ui.js", "/curves/calculate"),
                           ("/assistant.js", "/assistant/ask")):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            self.assertIn(text, response.text)

    def test_only_editor_frontend_remains(self):
        response = self.client.get("/", follow_redirects=False)
        self.assertEqual(response.status_code, 307)
        self.assertEqual(response.headers["location"], "/curves-ui.html")
        for path in ("/app.js", "/style.css"):
            self.assertEqual(self.client.get(path).status_code, 404)
        page = self.client.get("/").text
        self.assertNotIn("Исходный интерфейс и риск портфеля", page)
        self.assertNotIn("Процентный риск портфеля", page)

    def test_no_curves_yet(self):
        self.assertEqual(self.client.get("/api/v1/curves/latest").status_code, 404)

    def test_calculate_twice_and_read_results(self):
        first = self.calculate()
        second = self.calculate()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertNotEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(second.json()["status"], "built")
        self.assertEqual(second.json()["trade_date"], date(2026, 8, 31).isoformat())

        snapshot_id = self.client.get("/api/v1/curves/latest").json()["id"]
        base = self.client.get(f"/api/v1/curves/{snapshot_id}/base").json()
        self.assertEqual(len(base), 19)

        scenarios = self.client.get("/api/v1/scenarios").json()
        self.assertEqual(len(scenarios), 6)
        shifted = self.client.get(
            f"/api/v1/curves/{snapshot_id}/scenarios/{scenarios[0]['id']}"
        ).json()
        self.assertEqual(len(shifted), 19)
        # Старый расчёт остаётся доступен после повторного импорта.
        self.assertEqual(len(self.client.get(f"/api/v1/curves/{first.json()['id']}/base").json()), 19)
        history = self.client.get("/api/v1/curves/history").json()
        self.assertEqual([s["id"] for s in history], [second.json()["id"], first.json()["id"]])
        term = self.client.get(f"/api/v1/curves/{snapshot_id}/term-structure").json()
        self.assertEqual(float(term[-1]["tenor_years"]), 30)
        self.assertTrue(second.json()["fetched_at"].endswith(("Z", "+00:00")))

    def test_curve_csv_reaches_30_and_bucket_csv_keeps_midpoints(self):
        import csv
        import io
        snapshot_id = self.calculate().json()["id"]
        response = self.client.get(f"/api/v1/exports/curves/{snapshot_id}/moex.csv")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.text)))
        self.assertEqual(len(rows), 7 * 19)
        for code in {r["scenario"] for r in rows}:
            self.assertEqual(max(float(r["tenor_years"]) for r in rows if r["scenario"] == code), 30)
        response = self.client.get(f"/api/v1/exports/curves/{snapshot_id}/buckets.csv")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.text)))
        self.assertEqual(max(float(r["tenor_years"]) for r in rows), 25)

    def test_history_and_term_errors(self):
        self.assertEqual(self.client.get("/api/v1/curves/history").json(), [])
        self.assertEqual(self.client.get("/api/v1/curves/999/term-structure").status_code, 404)
        snapshot_id = self.calculate().json()["id"]
        self.assertEqual(self.client.get(
            f"/api/v1/curves/{snapshot_id}/term-structure?scenario=missing"
        ).status_code, 404)

    def test_results_need_portfolio(self):
        self.calculate()
        self.assertEqual(self.client.get("/api/v1/results").status_code, 404)

    def test_results_for_demo_portfolio(self):
        self.calculate()
        with next(app.dependency_overrides[get_db]()) as session:
            self.assertEqual(portfolio_repo.ensure_demo_portfolio(session), 8)
            self.assertEqual(portfolio_repo.ensure_demo_portfolio(session), 0)

        self.assertEqual(len(self.client.get("/api/v1/portfolio").json()), 8)
        results = self.client.get("/api/v1/results").json()
        self.assertEqual(len(results["scenarios"]), 6)
        worst = min(results["scenarios"], key=lambda item: item["delta_npv"])
        self.assertEqual(results["economic_capital"]["scenario_code"], worst["code"])
        self.assertEqual(results["economic_capital"]["value"], worst["delta_npv"])

    def test_position_validation(self):
        response = self.client.post("/api/v1/portfolio", json={
            "name": "x", "amount": 1, "rate": 1, "maturity_months": 3, "repricing_months": 6,
        })
        self.assertEqual(response.status_code, 422)

    def test_calculate_for_date(self):
        with patch(FETCH, return_value=moex_params()) as fetch:
            response = self.client.post(
                "/api/v1/curves/calculate", params={"trade_date": "2026-08-31"}
            )
        self.assertEqual(response.status_code, 200)
        fetch.assert_called_once_with(date(2026, 8, 31))

    def test_rebuild_is_queued(self):
        snapshot_id = self.calculate().json()["id"]
        with patch("api.routers.curves.Queue") as queue:
            queue.return_value.enqueue.return_value.id = "job-1"
            response = self.client.post(f"/api/v1/curves/{snapshot_id}/rebuild")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"task_id": "job-1", "status": "queued"})

    def test_worker_rebuild_returns_new_version_and_keeps_old(self):
        from worker.tasks import rebuild_snapshot
        original_id = self.calculate().json()["id"]
        old = self.client.get(f"/api/v1/curves/{original_id}/base").json()
        with patch("worker.tasks.SessionLocal", self.session_factory):
            result = rebuild_snapshot(original_id)
        self.assertEqual(result["original_snapshot_id"], original_id)
        self.assertNotEqual(result["snapshot_id"], original_id)
        self.assertEqual(self.client.get(f"/api/v1/curves/{original_id}/base").json(), old)
        self.assertEqual(self.client.get("/api/v1/curves/latest").json()["id"], result["snapshot_id"])

    def test_rebuild_of_missing_snapshot(self):
        self.assertEqual(self.client.post("/api/v1/curves/999/rebuild").status_code, 404)

    def test_moex_failure_returns_502(self):
        with patch(FETCH, side_effect=httpx.ConnectError("no network")):
            response = self.client.post("/api/v1/curves/calculate")
        self.assertEqual(response.status_code, 502)
        self.assertIn("MOEX", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
