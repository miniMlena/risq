"""Smoke E2E: главная страница, health, Swagger UI."""
import pytest

pytestmark = pytest.mark.e2e


def test_home_redirects_to_curves_ui(page, e2e_server):
    response = page.goto(f"{e2e_server}/")
    assert response is not None and response.status == 200
    assert page.url.endswith("/curves-ui.html")
    assert "Кривые доходности" in page.content()
    assert page.locator("#assistant-toggle").is_visible()


def test_health_endpoint(api_client):
    response = api_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_docs_open(page, e2e_server):
    response = page.goto(f"{e2e_server}/docs")
    assert response is not None and response.status == 200
    assert "swagger" in page.content().lower() or "openapi" in page.content().lower()
