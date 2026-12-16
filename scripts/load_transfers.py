import os
import statistics
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import httpx

base = os.getenv("API_URL", "http://localhost:8000")
token = os.environ["ADMIN_TOKEN"]
count = int(os.getenv("REQUEST_COUNT", "50"))
workers = int(os.getenv("CONCURRENCY", "5"))
level = os.getenv("LEVEL", "custom")
headers = {"X-Admin-Token": token}

def create_account(name, balance):
    response = httpx.post(f"{base}/accounts", headers=headers, timeout=30,
        json={"owner_name": f"{name}-{uuid.uuid4().hex[:8]}", "initial_balance": str(balance)})
    response.raise_for_status()
    return response.json()["account_id"]

sender = os.getenv("SENDER_ID") or create_account("load-sender", 100000)
receiver = os.getenv("RECEIVER_ID") or create_account("load-receiver", 0)

def one_request(_):
    key = str(uuid.uuid4())
    started = time.perf_counter()
    try:
        response = httpx.post(f"{base}/transfers",
            json={"from_account": sender, "to_account": receiver, "amount": "1.00"},
            headers={**headers, "Idempotency-Key": key}, timeout=30)
        code = response.status_code
    except httpx.HTTPError as exc:
        code = type(exc).__name__
    elapsed = (time.perf_counter() - started) * 1000
    return code, elapsed

started = time.perf_counter()
with ThreadPoolExecutor(max_workers=workers) as pool:
    results = list(pool.map(one_request, range(count)))
elapsed = time.perf_counter() - started
latencies = sorted(r[1] for r in results)
errors = [r for r in results if r[0] not in (200, 201)]
p95_index = min(len(latencies) - 1, int(0.95 * len(latencies)))
p99_index = min(len(latencies) - 1, int(0.99 * len(latencies)))
print({"level": level, "requests": count, "concurrency": workers, "seconds": round(elapsed, 2),
       "requests_per_second": round(count / elapsed, 2),
       "median_ms": round(statistics.median(latencies), 2),
       "p95_ms": round(latencies[p95_index], 2),
       "p99_ms": round(latencies[p99_index], 2),
       "max_ms": round(latencies[-1], 2),
       "errors": len(errors),
       "status_codes": dict(Counter(str(r[0]) for r in results))})
