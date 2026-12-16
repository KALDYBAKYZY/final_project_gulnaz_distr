import os
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import httpx

base = os.getenv("API_URL", "http://localhost:8000")
headers = {"X-Admin-Token": os.environ["ADMIN_TOKEN"]}
parallel = int(os.getenv("PARALLEL", "20"))

def create_account(name, balance):
    response = httpx.post(f"{base}/accounts", headers=headers, timeout=30,
        json={"owner_name": f"{name}-{uuid.uuid4().hex[:8]}", "initial_balance": str(balance)})
    response.raise_for_status()
    return response.json()["account_id"]

def send(sender, receiver, amount, key):
    response = httpx.post(f"{base}/transfers", timeout=60,
        json={"from_account": sender, "to_account": receiver, "amount": amount},
        headers={**headers, "Idempotency-Key": key})
    body = response.json()
    return response.status_code, body.get("transfer_id"), response.headers.get("X-Transfer-Attempts")

def balances():
    return {a["account_id"]: a["balance"] for a in httpx.get(f"{base}/accounts", timeout=30).json()}

print("=== Test 1: last-balance race ===")
sender = create_account("race-sender", "10.00")
receiver = create_account("race-receiver", "0.00")
print(f"sender balance 10.00, {parallel} parallel transfers of 10.00, each with a new key")
with ThreadPoolExecutor(max_workers=parallel) as pool:
    results = list(pool.map(lambda i: send(sender, receiver, "10.00", f"race-{uuid.uuid4()}"),
                            range(parallel)))
codes = Counter(r[0] for r in results)
retried = sum(1 for r in results if r[2] and int(r[2]) > 1)
final = balances()
print(f"status codes: {dict(codes)}")
print(f"requests that needed a database retry: {retried}")
print(f"sender balance after race: {final[sender]}")
print(f"receiver balance after race: {final[receiver]}")
race_ok = codes.get(201, 0) == 1 and final[sender] == "0.00" and final[receiver] == "10.00"
print("RACE TEST PASSED" if race_ok else "RACE TEST FAILED")

print()
print("=== Test 2: same idempotency key sent in parallel ===")
sender2 = create_account("idem-sender", "100.00")
receiver2 = create_account("idem-receiver", "0.00")
key = f"same-key-{uuid.uuid4()}"
print(f"{parallel} parallel requests of 5.00 with one key: {key}")
with ThreadPoolExecutor(max_workers=parallel) as pool:
    results = list(pool.map(lambda i: send(sender2, receiver2, "5.00", key), range(parallel)))
codes = Counter(r[0] for r in results)
ids = {r[1] for r in results if r[1]}
final = balances()
print(f"status codes: {dict(codes)}")
print(f"distinct transfer_id values: {len(ids)} -> {sorted(ids)}")
print(f"sender balance: {final[sender2]} (expected 95.00)")
idem_ok = len(ids) == 1 and codes.get(201, 0) == 1 and final[sender2] == "95.00"
print("IDEMPOTENCY TEST PASSED" if idem_ok else "IDEMPOTENCY TEST FAILED")
