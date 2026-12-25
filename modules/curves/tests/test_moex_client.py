from datetime import date
import unittest
from unittest.mock import patch

import httpx

from domain.moex.client import fetch_curve_from_moex


def moex_payload(**overrides):
    params = {"tradedate": "2026-08-31", "B1": "1522.22", "B2": "-258.59",
              "B3": "-399.68", "T1": "0.585", "G1": "0.04", "G2": None}
    params.update(overrides)
    return {"params": {"columns": list(params), "data": [list(params.values())]}}


class MoexClientTests(unittest.TestCase):
    def fetch(self, payload, trade_date=None, status=200):
        def respond(request):
            query = {"iss.only": "params", "iss.meta": "off"}
            if trade_date is not None:
                query["date"] = trade_date.isoformat()
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "iss.moex.com")
            self.assertEqual(request.url.path, "/iss/engines/stock/zcyc/securities.json")
            self.assertEqual(dict(request.url.params), query)
            return httpx.Response(status, json=payload)

        transport = httpx.MockTransport(respond)
        with patch("domain.moex.client.httpx.HTTPTransport", return_value=transport):
            return fetch_curve_from_moex(trade_date=trade_date)

    def test_latest_curve_parses_dates_and_numeric_values(self):
        result = self.fetch(moex_payload())
        self.assertEqual(result, {"trade_date": date(2026, 8, 31), "b1": 1522.22,
                                  "b2": -258.59, "b3": -399.68, "t1": 0.585, "g1": 0.04})

    def test_requests_a_curve_for_a_specific_date(self):
        requested = date(2026, 8, 31)
        self.assertEqual(self.fetch(moex_payload(), requested)["trade_date"], requested)

    def test_rejects_a_curve_for_a_different_date(self):
        with self.assertRaisesRegex(ValueError, "MOEX has no curve for 2026-08-30"):
            self.fetch(moex_payload(), date(2026, 8, 30))

    def test_rejects_responses_without_parameters(self):
        for payload in ({}, {"params": {"columns": ["B1"], "data": []}}):
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, "does not contain curve params"):
                    self.fetch(payload)

    def test_rejects_missing_trade_date(self):
        with self.assertRaisesRegex(ValueError, "Missing tradedate"):
            self.fetch(moex_payload(tradedate=None))

    def test_rejects_missing_required_curve_parameter(self):
        with self.assertRaisesRegex(ValueError, "Missing param T1"):
            self.fetch({"params": {"columns": ["tradedate", "B1", "B2", "B3"],
                                  "data": [["2026-08-31", 1522.22, -258.59, -399.68]]}})

    def test_http_failure_is_reported_to_caller(self):
        with self.assertRaises(httpx.HTTPStatusError) as raised:
            self.fetch({}, status=503)
        self.assertEqual(raised.exception.response.status_code, 503)
