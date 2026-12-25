"""E2E: загрузка кривой через UI, график, переключение сценариев."""
import pytest

pytestmark = pytest.mark.e2e


def _build_snapshot(api_client) -> int:
    """Построить снимок через API (MOEX замокан в _server.py)."""
    response = api_client.post("/api/v1/curves/calculate")
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_calculate_via_ui_shows_chart(page, api_client, e2e_server):
    snapshot_id = _build_snapshot(api_client)

    page.goto(f"{e2e_server}/curves-ui.html")
    page.locator("#history").select_option(str(snapshot_id))
    page.locator("#open").click()

    # График отрисован: SVG с polyline и точками.
    chart = page.locator("#chart svg")
    chart.wait_for(state="visible", timeout=15000)
    assert chart.locator("polyline").count() >= 1
    assert chart.locator("circle").count() >= 19

    # Сводка обновилась.
    assert page.locator("#summary-horizon").inner_text() == "30 лет"
    assert page.locator("#summary-scenarios").inner_text() == "06"

    # Таблица значений: по умолчанию отмечены base + parallel_up -> 2 x 19 точек.
    page.locator(".points-details summary").click()
    rows = page.locator("#points tr")
    assert rows.count() == 1 + 2 * 19


def test_scenario_switch_changes_curve(page, api_client, e2e_server):
    snapshot_id = _build_snapshot(api_client)
    page.goto(f"{e2e_server}/curves-ui.html")
    page.locator("#history").select_option(str(snapshot_id))
    page.locator("#open").click()
    page.locator("#chart svg").wait_for(state="visible", timeout=15000)

    # По умолчанию отмечены base + parallel_up.
    parallel = page.locator("#choices input[value='parallel_up']")
    steepener = page.locator("#choices input[value='steepener']")
    assert parallel.is_checked()
    assert not steepener.is_checked()

    polylines_before = page.locator("#chart svg polyline").count()
    steepener.check()
    polylines_after = page.locator("#chart svg polyline").count()
    assert polylines_after == polylines_before + 1

    # Снятие parallel_up убирает его линию.
    parallel.uncheck()
    assert page.locator("#chart svg polyline").count() == polylines_after - 1


def test_calculate_button_builds_snapshot(page, api_client, e2e_server):
    """Кнопка 'Построить кривые' вызывает /curves/calculate (MOEX замокан)."""
    page.goto(f"{e2e_server}/curves-ui.html")
    page.locator("#calculate").click()
    page.locator("#status").filter(has_text="Готово").wait_for(timeout=20000)
    assert "снимок" in page.locator("#source").inner_text()
    assert page.locator("#chart svg").count() == 1
