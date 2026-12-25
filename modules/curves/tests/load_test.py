import asyncio
import statistics
import time

import httpx

BASE_URL = "http://193.23.220.38:3000"
DURATION_SEC = 60          # сколько крутить тест
CONCURRENCY = 10           # параллельных "пользователей"
RPS_LIMIT = 20             # макс. запросов в секунду (None = без лимита)

ENDPOINTS = [
    ("GET", "/api/v1/curves/latest"),
    ("GET", "/api/v1/curves/history?limit=20"),
    ("GET", "/health"),
]


async def worker(client: httpx.AsyncClient, results: list, stop_at: float, semaphore: asyncio.Semaphore):
    while time.monotonic() < stop_at:
        method, path = ENDPOINTS[int(time.monotonic() * 1000) % len(ENDPOINTS)]
        async with semaphore:
            started = time.perf_counter()
            try:
                response = await client.request(method, BASE_URL + path)
                results.append((time.perf_counter() - started, response.status_code))
            except Exception as exc:
                results.append((time.perf_counter() - started, f"ERR:{type(exc).__name__}"))


async def main():
    results: list = []
    semaphore = asyncio.Semaphore(CONCURRENCY)
    stop_at = time.monotonic() + DURATION_SEC

    limits = httpx.Limits(max_connections=CONCURRENCY * 2)
    async with httpx.AsyncClient(timeout=10.0, limits=limits) as client:
        tasks = [asyncio.create_task(worker(client, results, stop_at, semaphore))
                 for _ in range(CONCURRENCY)]
        await asyncio.gather(*tasks)

    if not results:
        print("Нет результатов — сервер недоступен?")
        return

    latencies = sorted(r[0] for r in results if isinstance(r[1], int))
    errors = [r for r in results if not isinstance(r[1], int)]
    codes = {}
    for _, code in results:
        codes[code] = codes.get(code, 0) + 1

    total = len(results)
    print(f"\n=== Итоги за {DURATION_SEC} сек ===")
    print(f"Запросов: {total}  ({total / DURATION_SEC:.1f} rps)")
    print(f"Коды ответов: {codes}")
    print(f"Ошибок: {len(errors)}")
    if latencies:
        print(f"Latency: min={latencies[0]*1000:.0f}ms "
              f"median={statistics.median(latencies)*1000:.0f}ms "
              f"p95={latencies[int(len(latencies)*0.95)]*1000:.0f}ms "
              f"max={latencies[-1]*1000:.0f}ms")


if __name__ == "__main__":
    asyncio.run(main())