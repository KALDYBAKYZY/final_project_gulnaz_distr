import os
import sys
import time
import uuid
from datetime import datetime
import httpx

base = os.getenv("API_URL", "http://localhost:8000")
headers = {"X-Admin-Token": os.environ["ADMIN_TOKEN"]}
duration = float(sys.argv[1]) if len(sys.argv) > 1 else 240
interval = float(os.getenv("PROBE_INTERVAL", "0.5"))
timeout = float(os.getenv("PROBE_TIMEOUT", "10"))

def now():
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]

def create_account(name, balance):
    response = httpx.post(f"{base}/accounts", headers=headers, timeout=30,
        json={"owner_name": f"{name}-{uuid.uuid4().hex[:8]}", "initial_balance": str(balance)})
    response.raise_for_status()
    return response.json()["account_id"]

sender = create_account("probe-sender", 100000)
receiver = create_account("probe-receiver", 0)
print(f"{now()} probe started duration={duration}s interval={interval}s timeout={timeout}s", flush=True)

results = []
stop_at = time.monotonic() + duration
try:
    while time.monotonic() < stop_at:
        sent_at = time.time()
        started = time.perf_counter()
        try:
            response = httpx.post(f"{base}/transfers", timeout=timeout,
                json={"from_account": sender, "to_account": receiver, "amount": "0.01"},
                headers={**headers, "Idempotency-Key": f"probe-{uuid.uuid4()}"})
            ok = response.status_code in (200, 201)
            detail = f"{response.status_code} attempts={response.headers.get('X-Transfer-Attempts', '-')}"
        except httpx.HTTPError as exc:
            ok = False
            detail = type(exc).__name__
        ms = (time.perf_counter() - started) * 1000
        done_at = time.time()
        results.append((sent_at, done_at, ok, ms))
        print(f"{now()} {'OK  ' if ok else 'FAIL'} {detail} {ms:.0f}ms", flush=True)
        time.sleep(max(0.0, interval - ms / 1000))
except KeyboardInterrupt:
    pass

ok_times = [r[1] for r in results if r[2]]
gaps = []
for previous, current in zip(ok_times, ok_times[1:]):
    if current - previous > max(2.0, interval * 4):
        gaps.append((previous, current, current - previous))
fmt = lambda t: datetime.fromtimestamp(t).strftime("%H:%M:%S.%f")[:-3]
print()
print("=== SUMMARY ===")
print(f"requests={len(results)} ok={sum(1 for r in results if r[2])} "
      f"failed={sum(1 for r in results if not r[2])}")
if results:
    print(f"max_latency_ms={max(r[3] for r in results):.0f}")
print("write-unavailable windows (gap between two successful writes):")
if not gaps:
    print("  none")
for start, end, seconds in gaps:
    print(f"  {fmt(start)} -> {fmt(end)}  {seconds:.1f}s")
