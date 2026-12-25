"""Фикстуры E2E: реальный uvicorn в подпроцессе + Playwright.

Сервер поднимается с:
- SQLite во временном файле (DATABASE_URL передаётся в подпроцесс);
- замоканным fetch_curve_from_moex (фикстура MOEX, без сети);
- замоканным services.curve_assistant._ask_model (без LLM и API-ключей).

Запуск: pytest tests/e2e -v  (нужны: pip install playwright && playwright install chromium)
"""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SERVER_SCRIPT = Path(__file__).resolve().parent / "_server.py"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_server(port: int, proc: subprocess.Popen, timeout: float = 30.0) -> None:
    import urllib.request

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"E2E-сервер завершился с кодом {proc.returncode}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.2)
    proc.terminate()
    raise RuntimeError("E2E-сервер не поднялся за отведённое время")


@pytest.fixture(scope="session")
def e2e_server(tmp_path_factory):
    """Поднять API в отдельном процессе; вернуть base_url."""
    pytest.importorskip("playwright.sync_api", reason="нужен playwright")
    port = _free_port()
    db_path = tmp_path_factory.mktemp("e2e_db") / "e2e.db"
    env = {
        "PYTHONPATH": str(ROOT / "src"),
        "PYTHONIOENCODING": "utf-8",
        "DATABASE_URL": f"sqlite:///{db_path}",
    }
    proc = subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT), str(db_path), str(port)],
        cwd=str(ROOT),
        env={**__import__("os").environ, **env},
        stdout=None,
        stderr=None,
    )
    try:
        _wait_for_server(port, proc)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="session")
def playwright_browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture()
def page(playwright_browser, e2e_server):
    context = playwright_browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    yield page
    context.close()


@pytest.fixture()
def api_client(e2e_server):
    """httpx-клиент к поднятому серверу для подготовки данных и проверок API."""
    httpx = pytest.importorskip("httpx")
    with httpx.Client(base_url=e2e_server, timeout=30) as client:
        yield client
