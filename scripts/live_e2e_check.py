#!/usr/bin/env python3
"""Сквозная HTTP-проверка запущенного стека Risq без зависимости от внешнего MOEX."""
from __future__ import annotations

import argparse
from decimal import Decimal
import json
import sys
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

KEY_RATE_HISTORY_CSV = (
    'indicator,date,rate\n'
    'CBKEY1M,2026-01-15,0.1300\n'
    'CBKEY1M,2026-05-15,0.1400\n'
    'CBKEY1M,2026-08-15,0.1650\n'
).encode('utf-8')

BASE_VALUATION_DATE = '2026-06-01'
COMPARE_VALUATION_DATE = '2026-09-01'

BASE_CURVE_POINTS: list[dict[str, str]] = [
    {'bucket_code': '3m', 'tenor_years': '0.25', 'rate_percent': '12.0'},
    {'bucket_code': '1y', 'tenor_years': '1', 'rate_percent': '12.5'},
    {'bucket_code': '3y', 'tenor_years': '3', 'rate_percent': '13.0'},
    {'bucket_code': '5y', 'tenor_years': '5', 'rate_percent': '13.5'},
    {'bucket_code': '10y', 'tenor_years': '10', 'rate_percent': '14.0'},
]

COMPARE_CURVE_POINTS: list[dict[str, str]] = [
    {'bucket_code': '3m', 'tenor_years': '0.25', 'rate_percent': '14.5'},
    {'bucket_code': '1y', 'tenor_years': '1', 'rate_percent': '15.0'},
    {'bucket_code': '3y', 'tenor_years': '3', 'rate_percent': '15.5'},
    {'bucket_code': '5y', 'tenor_years': '5', 'rate_percent': '16.0'},
    {'bucket_code': '10y', 'tenor_years': '10', 'rate_percent': '16.5'},
]


def _encode_multipart(
    fields: dict[str, str],
    files: list[tuple[str, str, bytes, str]],
) -> tuple[bytes, str]:
    """Кодирует поля и файлы в тело multipart/form-data.

    Args:
        fields: Текстовые поля формы.
        files: Список кортежей (имя поля, имя файла, содержимое, MIME-тип).

    Returns:
        Кортеж (байты тела запроса, значение заголовка Content-Type).
    """
    boundary = f'----RisqE2EBoundary{uuid.uuid4().hex}'
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f'{value}\r\n'.encode('utf-8')
        )
    for field_name, filename, content, content_type in files:
        header = (
            f'--{boundary}\r\n'
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f'Content-Type: {content_type}\r\n\r\n'
        ).encode('utf-8')
        parts.append(header + content + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode('utf-8'))
    return b''.join(parts), f'multipart/form-data; boundary={boundary}'


def _request_json(
    base_url: str,
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    expected_statuses: tuple[int, ...] = (200,),
    timeout: float = 120.0,
) -> Any:
    """Выполняет HTTP-запрос и возвращает разобранный JSON-ответ.

    Args:
        base_url: Базовый URL развернутого стека Risq.
        method: HTTP-метод (GET, POST и т.д.).
        path: Относительный путь маршрута API.
        payload: Необязательный словарь для сериализации в JSON.
        raw_body: Необязательное сырое тело запроса (например, multipart).
        content_type: Значение заголовка Content-Type.
        expected_statuses: Кортеж допустимых HTTP-статусов.
        timeout: Таймаут запроса в секундах.

    Returns:
        Разобранный JSON-ответ сервера.

    Raises:
        RuntimeError: При сетевой ошибке или неожиданном HTTP-статусе.
    """
    url = base_url.rstrip('/') + path
    headers = {'User-Agent': 'Risq-Live-E2E/1', 'Accept': 'application/json'}
    data: bytes | None = raw_body
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    elif content_type is not None:
        headers['Content-Type'] = content_type

    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            status_code = resp.status
            body = resp.read()
    except HTTPError as exc:
        err_body = exc.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'{method} {path} вернул HTTP {exc.code}: {err_body[:1000]}') from exc
    except URLError as exc:
        raise RuntimeError(f'Сетевая ошибка при {method} {path}: {exc}') from exc

    if status_code not in expected_statuses:
        text = body.decode('utf-8', errors='replace')
        raise RuntimeError(
            f'{method} {path} вернул неожиданный статус HTTP {status_code} '
            f'(ожидалось {expected_statuses}): {text[:1000]}'
        )
    try:
        return json.loads(body.decode('utf-8'))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f'{method} {path} вернул невалидный JSON: {exc}') from exc


def _wait_for_run(
    base_url: str,
    initial_run: dict[str, Any],
    *,
    timeout: float,
    poll_interval: float,
) -> dict[str, Any]:
    """Ожидает завершения синхронного или фонового запуска через GET /api/runs/{run_id}.

    Args:
        base_url: Базовый URL развернутого стека Risq.
        initial_run: Первичный ответ создания запуска.
        timeout: Максимальное время ожидания в секундах.
        poll_interval: Пауза между опросами в секундах.

    Returns:
        Финальный словарь состояния запуска.

    Raises:
        RuntimeError: Если запуск не завершился за отведенное время.
    """
    run = initial_run
    run_id = str(run['run_id'])
    deadline = time.monotonic() + timeout
    while run.get('status') in {'queued', 'running'}:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(
                f'Истек таймаут ожидания запуска {run_id} (последний статус: {run.get("status")})'
            )
        time.sleep(min(poll_interval, remaining))
        req_timeout = max(1.0, deadline - time.monotonic())
        run = _request_json(base_url, 'GET', f'/api/runs/{run_id}', expected_statuses=(200,), timeout=req_timeout)
    return run


def _assert_condition(condition: bool, message: str) -> None:
    """Проверяет условие и выбрасывает RuntimeError с понятным сообщением.

    Args:
        condition: Булево условие для проверки.
        message: Текст ошибки при нарушении условия.

    Raises:
        RuntimeError: Если условие ложно.
    """
    if not condition:
        raise RuntimeError(message)


def run_live_e2e(
    base_url: str,
    *,
    timeout: float = 120.0,
    poll_interval: float = 0.5,
) -> dict[str, Any]:
    """Выполняет полный сквозной сценарий проверки Risq по HTTP.

    Args:
        base_url: Базовый URL работающего приложения Risq.
        timeout: Максимальное время ожидания одного шага в секундах.
        poll_interval: Интервал опроса статуса фоновых задач в секундах.

    Returns:
        Компактная JSON-сводка результатов всех шагов проверки.
    """
    # 1. Загрузка истории ключевой ставки CBKEY1M.
    multipart_body, multipart_ct = _encode_multipart(
        fields={'source': 'Live E2E CBKEY1M History'},
        files=[('file', 'key_rate_e2e.csv', KEY_RATE_HISTORY_CSV, 'text/csv')],
    )
    history = _request_json(
        base_url,
        'POST',
        '/api/data/key-rates/import',
        raw_body=multipart_body,
        content_type=multipart_ct,
        expected_statuses=(201,),
        timeout=timeout,
    )
    history_id = str(history['id'])

    # 2. Генерация смешанного портфеля из 60 сделок (FIXED + FLOAT + cap/floor + segments).
    gen_initial = _request_json(
        base_url,
        'POST',
        '/api/portfolios/generate',
        payload={
            'name': 'Live E2E Mixed Portfolio',
            'portfolio_type': 'mixed',
            'count': 60,
            'valuation_date': BASE_VALUATION_DATE,
            'seed': 101,
            'credit_share': 70,
            'fixed_share': 50,
            'min_float_spread_percent': 1.0,
            'max_float_spread_percent': 4.0,
            'include_caps_floors': True,
            'include_segments': True,
        },
        expected_statuses=(200, 201, 202),
        timeout=timeout,
    )
    gen_run = _wait_for_run(base_url, gen_initial, timeout=timeout, poll_interval=poll_interval)
    _assert_condition(
        gen_run.get('status') == 'succeeded',
        f'Генерация портфеля завершилась со статусом {gen_run.get("status")}: {gen_run.get("error_summary")}',
    )
    portfolio_id = str(gen_run['result']['portfolio_id'])

    # 3. Импорт первого снимка срочной кривой Quantum (без внешней зависимости от MOEX).
    snap1 = _request_json(
        base_url,
        'POST',
        '/api/curves/import',
        payload={
            'source': 'quantum_cached',
            'trade_date': BASE_VALUATION_DATE,
            'curve_type': 'quantum_term',
            'convention': 'annual_effective_ACT365',
            'points': BASE_CURVE_POINTS,
        },
        expected_statuses=(201,),
        timeout=timeout,
    )
    snap1_id = str(snap1['id'])

    # 4. Расчет версии 1 на базовую дату (выполняется до создания версии 2).
    calc1_initial = _request_json(
        base_url,
        'POST',
        f'/api/portfolios/{portfolio_id}/calculate',
        payload={'snapshot_id': snap1_id, 'history_id': history_id},
        expected_statuses=(200, 201, 202),
        timeout=timeout,
    )
    calc1_run = _wait_for_run(base_url, calc1_initial, timeout=timeout, poll_interval=poll_interval)
    _assert_condition(
        calc1_run.get('status') == 'succeeded',
        f'Расчет версии 1 завершился со статусом {calc1_run.get("status")}: '
        f'{calc1_run.get("error_summary") or (calc1_run.get("result") or {}).get("valuation_reason")}',
    )
    res1 = calc1_run.get('result') or {}
    _assert_condition(int(res1.get('cashflow_event_count', 0)) > 0, 'Версия 1: cashflow_event_count <= 0')
    _assert_condition(int(res1.get('event_count', 0)) > 0, 'Версия 1: event_count <= 0')
    run1_id = str(calc1_run['run_id'])
    npv1 = Decimal(str(res1['npv']))

    # 5. Создание версии 2 портфеля в режиме roll_forward.
    version2 = _request_json(
        base_url,
        'POST',
        f'/api/portfolios/{portfolio_id}/versions',
        payload={'mode': 'roll_forward', 'valuation_date': COMPARE_VALUATION_DATE},
        expected_statuses=(201,),
        timeout=timeout,
    )
    _assert_condition(int(version2.get('version_no', 0)) == 2, f'Ожидалась версия 2, получено: {version2}')

    # 6. Импорт второго снимка кривой со сдвигом +250 б.п.
    snap2 = _request_json(
        base_url,
        'POST',
        '/api/curves/import',
        payload={
            'source': 'quantum_cached',
            'trade_date': COMPARE_VALUATION_DATE,
            'curve_type': 'quantum_term',
            'convention': 'annual_effective_ACT365',
            'points': COMPARE_CURVE_POINTS,
        },
        expected_statuses=(201,),
        timeout=timeout,
    )
    snap2_id = str(snap2['id'])

    # 7. Расчет версии 2 на сравниваемую дату.
    calc2_initial = _request_json(
        base_url,
        'POST',
        f'/api/portfolios/{portfolio_id}/calculate',
        payload={'snapshot_id': snap2_id, 'history_id': history_id},
        expected_statuses=(200, 201, 202),
        timeout=timeout,
    )
    calc2_run = _wait_for_run(base_url, calc2_initial, timeout=timeout, poll_interval=poll_interval)
    _assert_condition(
        calc2_run.get('status') == 'succeeded',
        f'Расчет версии 2 завершился со статусом {calc2_run.get("status")}: '
        f'{calc2_run.get("error_summary") or (calc2_run.get("result") or {}).get("valuation_reason")}',
    )
    res2 = calc2_run.get('result') or {}
    _assert_condition(int(res2.get('cashflow_event_count', 0)) > 0, 'Версия 2: cashflow_event_count <= 0')
    _assert_condition(int(res2.get('event_count', 0)) > 0, 'Версия 2: event_count <= 0')
    run2_id = str(calc2_run['run_id'])
    npv2 = Decimal(str(res2['npv']))
    _assert_condition(npv1 != npv2, 'NPV на базовую и сравниваемую даты совпали')

    # 8. Расчет экономического капитала (6 сценариев Базеля IRRBB).
    ec = _request_json(
        base_url,
        'POST',
        '/api/analysis/economic-capital',
        payload={'base_run_id': run2_id},
        expected_statuses=(200,),
        timeout=timeout,
    )
    _assert_condition(len(ec.get('scenarios', [])) == 6, f'Ожидалось 6 сценариев Базеля, получено {len(ec.get("scenarios", []))}')
    _assert_condition(bool(ec.get('worst_scenario')), 'Отсутствует worst_scenario в ответе economic-capital')
    _assert_condition(Decimal(str(ec['economic_capital'])) >= 0, 'economic_capital отрицателен')
    _assert_condition(ec.get('has_float_deals') is True, 'Ожидалось has_float_deals=True')

    # 9. Сборка аналитического датасета из двух расчетов Risq.
    dataset = _request_json(
        base_url,
        'POST',
        '/api/factor-datasets/from-runs',
        payload={'run_ids': [run1_id, run2_id], 'target_metric': 'npv', 'name': 'Live E2E NPV Dataset'},
        expected_statuses=(201,),
        timeout=timeout,
    )
    dataset_id = str(dataset['id'])
    feature_columns = list(dataset.get('feature_columns') or [])
    _assert_condition(int(dataset.get('row_count', 0)) >= 100, f'Слишком мало строк в датасете: {dataset.get("row_count")}')
    _assert_condition(len(dataset.get('periods') or []) == 2, f'Ожидалось 2 периода, получено: {dataset.get("periods")}')
    leaked = {'npv', 'pv', 'balance'}.intersection(feature_columns)
    _assert_condition(not leaked, f'Обнаружена утечка целевых признаков: {sorted(leaked)}')
    _assert_condition(isinstance(dataset.get('profile'), dict) and bool(dataset['profile']), 'Отсутствует профиль датасета')

    # 10. Нелинейный факторный анализ (LightGBM + TreeSHAP).
    factor_run = _request_json(
        base_url,
        'POST',
        '/api/factor-analysis/run',
        payload={
            'dataset_id': dataset_id,
            'base_period': BASE_VALUATION_DATE,
            'compare_period': COMPARE_VALUATION_DATE,
            'aggregation': 'sum',
            'n_bootstrap': 4,
        },
        expected_statuses=(201,),
        timeout=timeout,
    )
    _assert_condition(factor_run.get('status') == 'succeeded', f'Факторный анализ не удался: {factor_run}')
    factor_run_id = str(factor_run['id'])
    f_result = factor_run['result']
    f_summary = f_result['summary']
    actual_delta = float(f_summary['actual_delta'])
    reconstructed = (
        float(f_summary['explained_delta'])
        + float(f_summary['volume_base_effect'])
        + float(f_summary['unexplained_residual'])
    )
    additive_error = abs(actual_delta - reconstructed)
    _assert_condition(additive_error < 1e-4, f'Нарушено аддитивное тождество: ошибка {additive_error}')
    reliability_status = str(f_result['reliability']['status'])
    _assert_condition(reliability_status != 'insufficient_data', 'Факторный анализ вернул insufficient_data')
    _assert_condition(bool(f_result.get('local_attribution')), 'Пустой local_attribution')
    _assert_condition(bool(f_result.get('global_importance')), 'Пустой global_importance')
    _assert_condition(bool(f_result.get('baseline_comparison')), 'Пустой baseline_comparison')

    # 11. Офлайн-объяснение и Q&A с обязательным факт-чеком.
    explain_general = _request_json(
        base_url,
        'POST',
        f'/api/factor-analysis/runs/{factor_run_id}/explain',
        payload={'provider': 'offline'},
        expected_statuses=(201,),
        timeout=timeout,
    )
    _assert_condition(
        explain_general.get('fact_check_status') == 'passed',
        f'Факт-чек общего объяснения не пройден: {explain_general.get("fact_check")}',
    )
    _assert_condition(
        explain_general['fact_check'].get('unverified_claims') == [],
        f'Есть неподтвержденные числа в общем объяснении: {explain_general["fact_check"].get("unverified_claims")}',
    )
    _assert_condition(
        explain_general['fact_check'].get('sign_mismatches') == [],
        f'Есть ошибки знака в общем объяснении: {explain_general["fact_check"].get("sign_mismatches")}',
    )

    explain_qa = _request_json(
        base_url,
        'POST',
        f'/api/factor-analysis/runs/{factor_run_id}/explain',
        payload={
            'provider': 'offline',
            'question': 'Какой главный фактор объяснил изменение NPV между датами?',
        },
        expected_statuses=(201,),
        timeout=timeout,
    )
    _assert_condition(
        explain_qa.get('fact_check_status') == 'passed',
        f'Факт-чек Q&A не пройден: {explain_qa.get("fact_check")}',
    )
    _assert_condition(
        explain_qa['fact_check'].get('unverified_claims') == [],
        f'Есть неподтвержденные числа в Q&A: {explain_qa["fact_check"].get("unverified_claims")}',
    )
    _assert_condition(
        explain_qa['fact_check'].get('sign_mismatches') == [],
        f'Есть ошибки знака в Q&A: {explain_qa["fact_check"].get("sign_mismatches")}',
    )

    top_factor = f_result['local_attribution'][0]
    return {
        'status': 'passed',
        'base_url': base_url,
        'history_id': history_id,
        'portfolio_id': portfolio_id,
        'valuation_runs': {
            'base': {
                'run_id': run1_id,
                'date': BASE_VALUATION_DATE,
                'npv': str(npv1),
                'cashflow_events': int(res1['cashflow_event_count']),
            },
            'compare': {
                'run_id': run2_id,
                'date': COMPARE_VALUATION_DATE,
                'npv': str(npv2),
                'cashflow_events': int(res2['cashflow_event_count']),
            },
            'delta_npv': str(npv2 - npv1),
        },
        'economic_capital': {
            'scenarios_count': len(ec['scenarios']),
            'worst_scenario': ec['worst_scenario'],
            'economic_capital': str(ec['economic_capital']),
            'has_float_deals': ec['has_float_deals'],
        },
        'factor_dataset': {
            'dataset_id': dataset_id,
            'row_count': int(dataset['row_count']),
            'periods': dataset['periods'],
            'feature_count': len(feature_columns),
        },
        'factor_analysis': {
            'run_id': factor_run_id,
            'reliability': reliability_status,
            'actual_delta': actual_delta,
            'additive_error': additive_error,
            'top_factor': {
                'feature': top_factor['feature'],
                'contribution': top_factor['contribution'],
            },
        },
        'llm_explanations': {
            'general': {
                'id': explain_general['id'],
                'provider': explain_general['provider'],
                'fact_check_status': explain_general['fact_check_status'],
            },
            'qa': {
                'id': explain_qa['id'],
                'provider': explain_qa['provider'],
                'fact_check_status': explain_qa['fact_check_status'],
            },
        },
    }


def main() -> None:
    """Точка входа CLI для сквозной проверки запущенного стека Risq."""
    parser = argparse.ArgumentParser(
        description='Сквозная HTTP-проверка запущенного стека Risq (cfgen, IRRBB, ML-факторы, LLM факт-чек).'
    )
    parser.add_argument(
        '--url',
        default='http://localhost:3000',
        help='Базовый URL развернутого Risq (по умолчанию: http://localhost:3000)',
    )
    parser.add_argument(
        '--timeout',
        type=float,
        default=120.0,
        help='Таймаут ожидания каждого шага в секундах (по умолчанию: 120.0)',
    )
    parser.add_argument(
        '--poll-interval',
        type=float,
        default=0.5,
        help='Интервал опроса фоновых задач в секундах (по умолчанию: 0.5)',
    )
    args = parser.parse_args()
    try:
        summary = run_live_e2e(
            args.url,
            timeout=args.timeout,
            poll_interval=args.poll_interval,
        )
    except Exception as exc:
        print(f'LIVE E2E FAILED: {exc}', file=sys.stderr)
        raise SystemExit(1) from exc
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
