import importlib.util
import unittest
from unittest.mock import patch

from test_curve_pipeline import moex_params

HAS_DEPS = all(
    importlib.util.find_spec(m) for m in ("fastapi", "httpx", "psycopg", "redis", "rq", "sqlalchemy")
)

if HAS_DEPS:
    import csv
    import io

    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from api.deps import get_db
    from api.main import app
    from db.models import CurveSnapshot, Scenario
    from db.models.base import Base
    from db.repositories import curve_repo, portfolio_repo

FETCH = "services.curve_pipeline.fetch_curve_from_moex"
SHIFT = {"tenor_years": 1, "shift_bp": 100}


def scenario_payload(**changes):
    payload = {"code": "custom_1", "name": "Custom", "scenario_type": "custom",
               "shifts": [SHIFT, {"tenor_years": 5, "shift_bp": -50}]}
    payload.update(changes)
    return payload


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session_factory = sessionmaker(bind=engine, expire_on_commit=False)

        def override_db():
            with self.session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        self.addCleanup(app.dependency_overrides.clear)
        # 500 нужно видеть как статус, а не как исключение внутри теста
        self.client = TestClient(app, raise_server_exceptions=False)

    def calculate(self):
        with patch(FETCH, return_value=moex_params()):
            return self.client.post("/api/v1/curves/calculate")

    def with_demo_portfolio(self):
        with self.session_factory() as session:
            portfolio_repo.ensure_demo_portfolio(session)

    def set_snapshot_status(self, snapshot_id, status):
        with self.session_factory() as session:
            session.get(CurveSnapshot, snapshot_id).status = status
            session.commit()


@unittest.skipUnless(HAS_DEPS, "нужны зависимости API")
class CurveEditorTests(ApiTestCase):
    def test_reads_parameters_from_saved_snapshot(self):
        snapshot_id = self.calculate().json()["id"]

        response = self.client.get(f"/api/v1/curve-ui/{snapshot_id}/parameters")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["id"], snapshot_id)
        self.assertEqual(body["trade_date"], "2026-08-31")
        self.assertEqual(body["source"], "moex_iss")
        expected = moex_params()
        del expected["trade_date"]
        self.assertEqual({name: float(value) for name, value in body["parameters"].items()}, expected)

    def test_recalculation_creates_new_built_snapshot(self):
        original = self.calculate().json()
        response = self.client.post(f"/api/v1/curve-ui/{original['id']}/recalculate")

        self.assertEqual(response.status_code, 200)
        rebuilt = response.json()
        self.assertNotEqual(rebuilt["id"], original["id"])
        self.assertEqual(rebuilt["trade_date"], original["trade_date"])
        self.assertEqual(rebuilt["status"], "built")
        curves = [self.client.get(f"/api/v1/curves/{item['id']}/base") for item in (original, rebuilt)]
        self.assertEqual([curve.status_code for curve in curves], [200, 200])
        self.assertEqual(curves[0].json(), curves[1].json())

    def test_missing_snapshot_is_reported_as_not_found(self):
        response = self.client.get("/api/v1/curve-ui/999/parameters")
        self.assertEqual(response.status_code, 404)

    def test_curve_csv_import_is_unavailable(self):
        page = self.client.get("/curves-ui.html")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn('type="file"', page.text)

        response = self.client.post("/api/v1/curve-ui/import-points",
                                    content="tenor_years,rate\n1,0.10\n2,0.12\n",
                                    headers={"Content-Type": "text/plain"})
        self.assertIn(response.status_code, (404, 405))


@unittest.skipUnless(HAS_DEPS, "нужны зависимости API")
class InputValidation(ApiTestCase):
    def test_unknown_ids_are_404(self):
        self.calculate()
        for path in ("/curves/999/base", "/curves/999/scenarios/1", "/curves/1/scenarios/999",
                     "/scenarios/999", "/curves/0/base"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get("/api/v1" + path).status_code, 404)

    def test_garbage_ids_are_422(self):
        for path in ("/curves/abc/base", "/scenarios/x", "/curves/1/scenarios/y"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get("/api/v1" + path).status_code, 422)

    def test_garbage_trade_date_is_422(self):
        for value in ("2026-13-45", "вчера", "31.08.2026"):
            with self.subTest(value=value):
                response = self.client.post("/api/v1/curves/calculate", params={"trade_date": value})
                self.assertEqual(response.status_code, 422)

    def test_position_validation(self):
        base = {"name": "x", "amount": 100, "rate": 10, "maturity_months": 12, "repricing_months": 12}
        for changes in ({"rate": -1}, {"maturity_months": 0}, {"repricing_months": 0},
                        {"repricing_months": 13}, {"amount": "много"}, {"name": None}):
            with self.subTest(changes=changes):
                response = self.client.post("/api/v1/portfolio", json={**base, **changes})
                self.assertEqual(response.status_code, 422)

    def test_duplicate_scenario_code_is_409(self):
        self.assertEqual(self.client.post("/api/v1/scenarios", json=scenario_payload()).status_code, 201)
        self.assertEqual(self.client.post("/api/v1/scenarios", json=scenario_payload()).status_code, 409)

    def test_scenario_with_duplicate_tenors_is_rejected(self):
        payload = scenario_payload(shifts=[SHIFT, {"tenor_years": "1.0000", "shift_bp": -50}])
        response = self.client.post("/api/v1/scenarios", json=payload)

        self.assertEqual(response.status_code, 422)
        self.assertIn("tenors must be unique", response.json()["detail"][0]["msg"])
        self.assertEqual(self.client.post("/api/v1/scenarios", json=scenario_payload()).status_code, 201)

    def test_scenario_rejects_tenors_that_would_be_rounded(self):
        payload = scenario_payload(shifts=[SHIFT, {"tenor_years": "1.00001", "shift_bp": -50}])
        response = self.client.post("/api/v1/scenarios", json=payload)

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"][0]["loc"], ["body", "shifts", 1, "tenor_years"])

    def test_scenario_requires_code_name_type_and_shifts(self):
        for field in ("code", "name", "scenario_type", "shifts"):
            with self.subTest(field=field):
                payload = scenario_payload()
                del payload[field]
                response = self.client.post("/api/v1/scenarios", json=payload)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["detail"][0]["loc"], ["body", field])

    def test_scenario_rejects_non_numeric_shift_fields(self):
        for field in ("tenor_years", "shift_bp"):
            with self.subTest(field=field):
                payload = scenario_payload(shifts=[{**SHIFT, field: "не число"}])
                response = self.client.post("/api/v1/scenarios", json=payload)
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["detail"][0]["loc"], ["body", "shifts", 0, field])

    def test_results_without_any_snapshot_is_404(self):
        self.assertEqual(self.client.get("/api/v1/results").status_code, 404)

    def test_results_for_unknown_snapshot_is_404(self):
        self.calculate()
        self.with_demo_portfolio()
        response = self.client.get("/api/v1/results", params={"snapshot_id": 999})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Snapshot not found")

    def test_results_for_snapshot_without_base_curve_is_404(self):
        built_id = self.calculate().json()["id"]
        with self.session_factory() as session:
            snapshot = curve_repo.copy_snapshot(session, session.get(CurveSnapshot, built_id))
            snapshot.status = "built"
            session.commit()
            incomplete_id = snapshot.id
        self.with_demo_portfolio()

        response = self.client.get("/api/v1/results", params={"snapshot_id": incomplete_id})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "Snapshot has no base curve")

    def test_results_reject_unbuilt_snapshot_even_when_it_has_points(self):
        snapshot_id = self.calculate().json()["id"]
        self.with_demo_portfolio()

        for status in ("pending", "failed"):
            with self.subTest(status=status):
                self.set_snapshot_status(snapshot_id, status)
                response = self.client.get("/api/v1/results", params={"snapshot_id": snapshot_id})
                self.assertEqual(response.status_code, 409)
                self.assertEqual(response.json()["detail"], "Snapshot is not ready for valuation")

    def test_results_for_invalid_discount_rate_is_409(self):
        snapshot_id = self.calculate().json()["id"]
        self.with_demo_portfolio()
        with self.session_factory() as session:
            for point in curve_repo.get_base_points(session, snapshot_id):
                point.rate = -150
            session.commit()

        response = self.client.get("/api/v1/results", params={"snapshot_id": snapshot_id})
        self.assertEqual(response.status_code, 409)
        self.assertIn("Discount rate must be greater than -100%", response.json()["detail"])

    def test_exports_for_missing_and_unbuilt_snapshots(self):
        self.assertEqual(self.client.get("/api/v1/exports/curves/999/moex.csv").status_code, 404)
        snapshot_id = self.calculate().json()["id"]
        self.set_snapshot_status(snapshot_id, "pending")
        self.assertEqual(self.client.get(f"/api/v1/exports/curves/{snapshot_id}/moex.csv").status_code, 409)



@unittest.skipUnless(HAS_DEPS, "нужны зависимости API")
class EndToEnd(ApiTestCase):
    def test_scenario_can_be_read_after_creation(self):
        payload = scenario_payload()
        created = self.client.post("/api/v1/scenarios", json=payload)
        self.assertEqual(created.status_code, 201)
        scenario_id = created.json()["id"]

        response = self.client.get(f"/api/v1/scenarios/{scenario_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "id": scenario_id,
            "code": payload["code"],
            "name": payload["name"],
            "scenario_type": "custom",
            "is_regulatory": False,
            "is_active": True,
        })

    def test_inactive_scenario_is_listed_only_when_requested(self):
        created = self.client.post("/api/v1/scenarios", json=scenario_payload())
        scenario_id = created.json()["id"]
        with self.session_factory() as session:
            session.get(Scenario, scenario_id).is_active = False
            session.commit()

        active = self.client.get("/api/v1/scenarios")
        all_scenarios = self.client.get("/api/v1/scenarios", params={"only_active": "false"})
        self.assertEqual(active.status_code, 200)
        self.assertEqual(all_scenarios.status_code, 200)
        self.assertNotIn(scenario_id, {item["id"] for item in active.json()})
        self.assertIn(scenario_id, {item["id"] for item in all_scenarios.json()})

    def test_custom_scenario_appears_after_recalculation(self):
        self.calculate()
        self.with_demo_portfolio()
        self.assertEqual(len(self.client.get("/api/v1/results").json()["scenarios"]), 6)

        self.client.post("/api/v1/scenarios", json=scenario_payload())
        # пока кривая не пересчитана, новый сценарий в результатах отсутствует
        self.assertEqual(len(self.client.get("/api/v1/results").json()["scenarios"]), 6)

        self.calculate()
        results = self.client.get("/api/v1/results").json()
        self.assertEqual(len(results["scenarios"]), 7)
        self.assertIn("custom_1", [item["code"] for item in results["scenarios"]])

    def test_economic_capital_matches_minimum_of_listed_scenarios(self):
        self.calculate()
        self.with_demo_portfolio()
        results = self.client.get("/api/v1/results").json()
        deltas = [item["delta_npv"] for item in results["scenarios"]]
        self.assertEqual(results["economic_capital"]["value"], min(deltas))

    def test_results_are_repeatable(self):
        first_snapshot_id = self.calculate().json()["id"]
        self.with_demo_portfolio()
        first_response = self.client.get("/api/v1/results")
        second_snapshot_id = self.calculate().json()["id"]
        second_response = self.client.get("/api/v1/results")

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        first, second = first_response.json(), second_response.json()
        self.assertNotEqual(first_snapshot_id, second_snapshot_id)
        self.assertEqual(first.pop("snapshot_id"), first_snapshot_id)
        self.assertEqual(second.pop("snapshot_id"), second_snapshot_id)
        self.assertEqual(second, first)

    def test_default_results_use_latest_successful_snapshot(self):
        built_id = self.calculate().json()["id"]
        failed_id = self.calculate().json()["id"]
        self.assertNotEqual(built_id, failed_id)
        self.set_snapshot_status(failed_id, "failed")
        self.with_demo_portfolio()

        response = self.client.get("/api/v1/results")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["snapshot_id"], built_id)

    def test_results_can_read_previous_snapshot(self):
        first_id = self.calculate().json()["id"]
        self.with_demo_portfolio()
        first = self.client.get("/api/v1/results", params={"snapshot_id": first_id})
        self.assertEqual(first.status_code, 200)
        new_id = self.calculate().json()["id"]
        self.assertNotEqual(first_id, new_id)

        previous = self.client.get("/api/v1/results", params={"snapshot_id": first_id})
        self.assertEqual(previous.status_code, 200)
        self.assertEqual(previous.json()["snapshot_id"], first_id)
        self.assertEqual(previous.json(), first.json())

    def test_moex_csv_has_all_points_and_fractions(self):
        snapshot_id = self.calculate().json()["id"]
        response = self.client.get(f"/api/v1/exports/curves/{snapshot_id}/moex.csv")
        self.assertEqual(response.status_code, 200)
        rows = list(csv.DictReader(io.StringIO(response.text)))
        self.assertEqual(len(rows), 19 * 7)                       # база + 6 сценариев
        self.assertEqual({r["scenario"] for r in rows} - {"base"}, set(
            s["code"] for s in self.client.get("/api/v1/scenarios").json()))
        for row in rows:
            self.assertLess(abs(float(row["rate"])), 1.0, row)    # доли, а не проценты

    def test_scenarios_list_is_stable_between_calls(self):
        self.calculate()
        first = [s["code"] for s in self.client.get("/api/v1/scenarios").json()]
        second = [s["code"] for s in self.client.get("/api/v1/scenarios").json()]
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
