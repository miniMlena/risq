"""Раннер E2E-сервера: uvicorn + SQLite + моки внешних сервисов.

Запускается как отдельный процесс из tests/e2e/conftest.py:
    python tests/e2e/_server.py <db_path> <port>

Что мокается (реальные MOEX и LLM не вызываются):
- services.curve_pipeline.fetch_curve_from_moex -> фикстура tests/fixtures/moex_zcyc_2026_08_31.json
- services.curve_assistant._ask_model -> детерминированный ModelAnswer
  (answered для вопросов про кривые, out_of_scope для посторонних).
"""
import json
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import uvicorn  # noqa: E402
from sqlalchemy import BigInteger  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(element, compiler, **kw):  # noqa: ANN001, ANN202
    return "INTEGER"


def moex_params():
    """Параметры MOEX из фикстуры (та же логика, что tests/test_curve_pipeline.py)."""
    payload = json.loads(
        (ROOT / "tests" / "fixtures" / "moex_zcyc_2026_08_31.json").read_text(encoding="utf-8")
    )
    row = dict(zip(payload["params"]["columns"], payload["params"]["data"][0]))
    params = {
        key.lower(): value for key, value in row.items()
        if key not in ("tradedate", "tradetime")
    }
    return {"trade_date": date(2026, 8, 31), **params}


def fake_ask_model(question: str, context: dict):
    """Детерминированный ответ 'модели': без сети и без API-ключей."""
    from services.curve_assistant import ModelAnswer, REFUSAL

    lowered = question.lower()
    if "погод" in lowered or "рецепт" in lowered or "борщ" in lowered:
        return ModelAnswer(status="out_of_scope", answer=REFUSAL, references=[])
    if "csv" in lowered or "экспорт" in lowered:
        return ModelAnswer(
            status="answered",
            answer="CSV содержит дату снимка, код сценария, срок и ставку.",
            references=["point_1"],
        )
    return ModelAnswer(
        status="answered",
        answer="Ставка на выбранном сроке отличается от базовой на величину сдвига сценария.",
        references=["point_1"],
    )


def main() -> None:
    db_path, port = sys.argv[1], int(sys.argv[2])

    import os

    os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ.setdefault("ASSISTANT_PROVIDER", "deepseek")
    os.environ.setdefault("DEEPSEEK_API_KEY", "e2e-mock")

    # Патчи должны быть активны до импорта api.main (lifespan/init_db).
    patcher_fetch = patch(
        # side_effect, а не return_value: load_curve делает params.pop("trade_date"),
        # поэтому каждый вызов должен получать новый dict.
        "services.curve_pipeline.fetch_curve_from_moex", side_effect=lambda *a, **kw: moex_params()
    )
    patcher_model = patch(
        "services.curve_assistant._ask_model", side_effect=fake_ask_model
    )
    patcher_fetch.start()
    patcher_model.start()

    from api.main import app  # noqa: E402

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
