# E2E-тесты (Playwright)

Полный прогон UI + API против реального uvicorn-сервера.

## Установка

```powershell
pip install playwright
playwright install chromium
```

## Запуск

```powershell
$env:PYTHONPATH="src"
python -m pytest tests/e2e -v
```

## Как это работает

- `conftest.py` поднимает `uvicorn api.main:app` в отдельном процессе
  (`_server.py`) на свободном порту, с SQLite во временном файле.
- MOEX (`fetch_curve_from_moex`) замокан фикстурой
  `tests/fixtures/moex_zcyc_2026_08_31.json` — сеть не используется.
- LLM-помощник замокан: `services.curve_assistant._ask_model` возвращает
  детерминированный `ModelAnswer` (answered / out_of_scope), API-ключи не нужны.
- Тесты не содержат `sleep`: ожидания через `wait_for` / `expect`-подобные
  локаторы Playwright.
