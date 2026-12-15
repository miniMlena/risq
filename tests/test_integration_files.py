"""Офлайн-проверки согласованности интеграционных файлов и версий модулей."""
from pathlib import Path
from types import ModuleType
import ast
import importlib.util
import re
import subprocess
import sys

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_CASHFLOW_SHA = '4689f297a7c10fa0faa6c59337371d07f8798c26'
EXPECTED_CURVES_SHA = 'b2ba2d72308e2e12385041ad3582c22c6cd1eef9'


def _load_bootstrap_pins() -> dict[str, tuple[str, str]]:
    """Извлекает словарь SOURCES из scripts/bootstrap.py через AST.

    Returns:
        Словарь с URL и закрепленными SHA коммитов для модулей.
    """
    src = (ROOT / 'scripts/bootstrap.py').read_text(encoding='utf-8')
    tree = ast.parse(src)
    assignments = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(getattr(target, 'id', '') == 'SOURCES' for target in node.targets)
    ]
    assert assignments, 'SOURCES assignment not found in scripts/bootstrap.py'
    return ast.literal_eval(assignments[0].value)


def _parse_env_file(path: Path) -> dict[str, str]:
    """Читает пары KEY=VALUE из шаблона переменных окружения.

    Args:
        path: Путь к файлу формата .env.

    Returns:
        Словарь переменных окружения без комментариев.
    """
    result: dict[str, str] = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if '=' in stripped and not stripped.startswith('#'):
            key, value = stripped.split('=', 1)
            result[key.strip()] = value.strip()
    return result


def _extract_settings_defaults(config_path: Path) -> dict[str, str]:
    """Извлекает строковые значения по умолчанию полей класса Settings.

    Args:
        config_path: Путь к файлу app/core/config.py.

    Returns:
        Словарь имен полей и их строковых дефолтов.
    """
    tree = ast.parse(config_path.read_text(encoding='utf-8'))
    defaults: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == 'Settings':
            for item in node.body:
                if (
                    isinstance(item, ast.AnnAssign)
                    and isinstance(item.target, ast.Name)
                    and isinstance(item.value, ast.Constant)
                    and isinstance(item.value.value, str)
                ):
                    defaults[item.target.id] = item.value.value
    return defaults


def test_upstream_pins_match_environment_and_compose() -> None:
    """Проверяет синхронность SHA cashflow и curves во всех конфигах и коде."""
    pins = _load_bootstrap_pins()
    cashflow_sha = pins['cashflow'][1]
    curves_sha = pins['curves'][1]
    assert cashflow_sha == EXPECTED_CASHFLOW_SHA
    assert curves_sha == EXPECTED_CURVES_SHA

    env = _parse_env_file(ROOT / '.env.example')
    assert env['QUANTUM_SHA'] == curves_sha
    assert env['NOSNITCHES_SHA'] == cashflow_sha

    compose = (ROOT / 'docker-compose.yml').read_text(encoding='utf-8')
    assert f'NOSNITCHES_SHA: ${{NOSNITCHES_SHA:-{cashflow_sha}}}' in compose
    assert compose.count(f'NOSNITCHES_SHA: ${{NOSNITCHES_SHA:-{cashflow_sha}}}') == 2
    assert f'QUANTUM_SHA: ${{QUANTUM_SHA:-{curves_sha}}}' in compose

    dockerfile_path = ROOT / 'modules/analytics/backend/Dockerfile'
    if dockerfile_path.is_file():
        dockerfile = dockerfile_path.read_text(encoding='utf-8')
        docker_match = re.search(r'^ARG\s+NOSNITCHES_SHA=([0-9a-f]{40})$', dockerfile, flags=re.M)
        assert docker_match is not None
        assert docker_match.group(1) == cashflow_sha

    config_path = ROOT / 'modules/analytics/backend/app/core/config.py'
    if config_path.is_file():
        settings_defaults = _extract_settings_defaults(config_path)
        assert settings_defaults['nosnitches_sha'] == cashflow_sha
        assert settings_defaults['quantum_sha'] == curves_sha


def test_compose_passes_llm_environment_without_secrets() -> None:
    """Проверяет передачу LLM-переменных в backend и worker без захардкоженных секретов."""
    compose_data = yaml.safe_load((ROOT / 'docker-compose.yml').read_text(encoding='utf-8'))
    services = compose_data['services']
    backend_env = services['backend']['environment']
    worker_env = services['worker']['environment']

    expected_env = {
        'LLM_PROVIDER': '${LLM_PROVIDER:-offline}',
        'LLM_API_KEY': '${LLM_API_KEY:-}',
        'LLM_BASE_URL': '${LLM_BASE_URL:-https://api.openai.com/v1}',
        'LLM_MODEL': '${LLM_MODEL:-gpt-4o-mini}',
        'YANDEX_API_KEY': '${YANDEX_API_KEY:-}',
        'YANDEX_FOLDER_ID': '${YANDEX_FOLDER_ID:-}',
        'YANDEX_MODEL': '${YANDEX_MODEL:-aliceai-llm-flash}',
        'DEEPSEEK_API_KEY': '${DEEPSEEK_API_KEY:-}',
        'DEEPSEEK_MODEL': '${DEEPSEEK_MODEL:-deepseek-chat}',
    }
    for service_env in (backend_env, worker_env):
        for key, expected_value in expected_env.items():
            assert service_env.get(key) == expected_value

    env_example = _parse_env_file(ROOT / '.env.example')
    assert env_example.get('LLM_PROVIDER') == 'offline'
    assert env_example.get('LLM_API_KEY') == ''
    assert env_example.get('LLM_BASE_URL') == 'https://api.openai.com/v1'
    assert env_example.get('LLM_MODEL') == 'gpt-4o-mini'
    assert env_example.get('YANDEX_API_KEY') == ''
    assert env_example.get('YANDEX_FOLDER_ID') == ''


def test_native_quantum_editor_and_proxy_not_stripped() -> None:
    """Проверяет, что bootstrap не вырезает редактор и прокси QuantumTeam."""
    src = (ROOT / 'scripts/bootstrap.py').read_text(encoding='utf-8')
    assert 'def patch_curves_ui' not in src
    assert 'patch_curves_ui()' not in src
    nginx = (ROOT / 'overlays/frontend/nginx.conf').read_text(encoding='utf-8')
    assert 'assistant(-drawer)?' in nginx
    assert 'location /api/v1/' in nginx
    assert 'location /api/' in nginx


def test_expert_data_ignored_by_default() -> None:
    """Проверяет, что экспертные фикстуры и артефакты исключены из Git."""
    ignores = (ROOT / '.gitignore').read_text(encoding='utf-8')
    assert 'reference/fixtures/' in ignores
    assert 'reference/out/' in ignores


def _load_smoke_module() -> ModuleType:
    """Загружает модуль scripts/smoke.py для модульного тестирования хелперов.

    Returns:
        Загруженный модуль smoke.
    """
    smoke_path = ROOT / 'scripts/smoke.py'
    spec = importlib.util.spec_from_file_location('risq_smoke_module', smoke_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_smoke_checks_include_assistant() -> None:
    """Проверяет, что smoke-тест включает все обязательные read-only маршруты."""
    smoke = _load_smoke_module()
    paths = [item[1] for item in smoke.CHECKS]
    expected_paths = [
        '/',
        '/api/health',
        '/api/capabilities',
        '/api/factor-datasets',
        '/api/factor-analysis/runs',
        '/api/v1/scenarios',
        '/quantum/curves-ui.html',
        '/assistant.js',
        '/assistant-drawer.css',
    ]
    for route in expected_paths:
        assert route in paths, f'Маршрут {route} отсутствует в scripts/smoke.py'


def test_smoke_validate_capabilities_payload_passing() -> None:
    """Проверяет успешную валидацию корректного ответа /api/capabilities."""
    smoke = _load_smoke_module()
    payload = {
        'capabilities': [
            {'code': 'data_profiler', 'status': 'Работает'},
            {'code': 'nonlinear_factor_analysis', 'status': 'Работает'},
            {'code': 'economic_capital', 'status': 'Работает'},
            {'code': 'llm_chat', 'status': 'Офлайн'},
        ]
    }
    errors = smoke.validate_capabilities_payload(payload)
    assert errors == []


def test_smoke_validate_capabilities_payload_failing() -> None:
    """Проверяет диагностику отсутствующих, запланированных и некорректных возможностей."""
    smoke = _load_smoke_module()

    bad_root_errors = smoke.validate_capabilities_payload(['unexpected'])
    assert bad_root_errors
    assert any('capabilities' in msg.lower() or 'словарь' in msg.lower() for msg in bad_root_errors)

    bad_list_errors = smoke.validate_capabilities_payload({'capabilities': 'not-a-list'})
    assert bad_list_errors

    missing_and_planned = {
        'capabilities': [
            {'code': 'data_profiler', 'status': 'Работает'},
            {'code': 'nonlinear_factor_analysis', 'status': 'Запланировано'},
            {'code': 'economic_capital', 'status': 'Работает'},
        ]
    }
    errors = smoke.validate_capabilities_payload(missing_and_planned)
    assert len(errors) == 2
    assert any('nonlinear_factor_analysis' in msg and 'Запланировано' in msg for msg in errors)
    assert any('llm_chat' in msg for msg in errors)


def test_live_e2e_check_script_ast_and_cli_help() -> None:
    """Проверяет синтаксическую корректность и CLI --help у scripts/live_e2e_check.py."""
    script_path = ROOT / 'scripts/live_e2e_check.py'
    assert script_path.is_file(), 'Отсутствует файл scripts/live_e2e_check.py'
    source = script_path.read_text(encoding='utf-8')
    tree = ast.parse(source, filename=str(script_path))
    assert isinstance(tree, ast.Module)

    result = subprocess.run(
        [sys.executable, str(script_path), '--help'],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert '--url' in result.stdout
