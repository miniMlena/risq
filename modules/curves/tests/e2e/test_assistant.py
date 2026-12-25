"""E2E: ИИ-помощник — диалог, ответ с evidence, out_of_scope."""
import pytest

pytestmark = pytest.mark.e2e


def _open_snapshot(page, api_client, e2e_server):
    response = api_client.post("/api/v1/curves/calculate")
    assert response.status_code == 200, response.text
    snapshot_id = response.json()["id"]
    page.goto(f"{e2e_server}/curves-ui.html")
    page.locator("#history").select_option(str(snapshot_id))
    page.locator("#open").click()
    page.locator("#chart svg").wait_for(state="visible", timeout=15000)
    return snapshot_id


def test_assistant_dialog_opens(page, api_client, e2e_server):
    _open_snapshot(page, api_client, e2e_server)
    page.locator("#assistant-toggle").click()
    dialog = page.locator("#assistant-dialog")
    assert dialog.evaluate("el => el.open") is True
    # Контекст снимка подставлен.
    assert "снимок" in page.locator("#assistant-context").inner_text().lower()
    assert page.locator("#assistant-send").is_enabled()


def test_assistant_answer_with_evidence(page, api_client, e2e_server):
    snapshot_id = _open_snapshot(page, api_client, e2e_server)
    page.locator("#assistant-toggle").click()

    page.locator("#assistant-question").fill("Какая ставка на тридцать лет?")
    page.locator("#assistant-send").click()

    # Ответ помощника + карточка evidence с числами из БД.
    answer = page.locator(".assistant-message").last
    answer.locator("strong").filter(has_text="Помощник").wait_for(timeout=15000)
    evidence = answer.locator(".assistant-evidence")
    assert evidence.count() >= 1
    text = evidence.first.inner_text()
    assert "б.п." in text or "п.п." in text
    assert "лет" in text
    # Привязка к снимку в подвале сообщения.
    assert f"#{snapshot_id}" in answer.inner_text()


def test_assistant_out_of_scope(page, api_client, e2e_server):
    _open_snapshot(page, api_client, e2e_server)
    page.locator("#assistant-toggle").click()

    # Вопрос проходит локальный фильтр (_in_scope), но мок-модель отвечает out_of_scope.
    page.locator("#assistant-question").fill("Какая ставка на тридцать лет и погода завтра?")
    page.locator("#assistant-send").click()

    answer = page.locator(".assistant-message").last
    answer.locator("strong").filter(has_text="Вне модуля кривых").wait_for(timeout=15000)
    assert "модулю кривых" in answer.inner_text()
    assert answer.locator(".assistant-evidence").count() == 0
