import hashlib
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import boto3
import httpx
import pytest

BASE = os.getenv("API_URL", "http://localhost:8000")
TOKEN = os.environ["ADMIN_TOKEN"]
RUN_ID = os.environ["RUN_ID"]
BUCKET = os.environ["S3_BUCKET"]
HEADERS = {"X-Admin-Token": TOKEN}
client = httpx.Client(base_url=BASE, timeout=30)
s3 = boto3.client(
    "s3",
    endpoint_url=os.getenv("S3_ENDPOINT_URL") or "http://localhost:9000",
)

def account(name, balance):
    response = client.post("/accounts", json={"owner_name": f"{name}-{uuid.uuid4()}",
        "initial_balance": str(balance)}, headers=HEADERS)
    assert response.status_code == 201, response.text
    return response.json()["account_id"]

def transfer(sender, receiver, amount, key=None):
    return client.post("/transfers", json={"from_account": sender, "to_account": receiver,
        "amount": str(amount)}, headers={**HEADERS, "Idempotency-Key": key or str(uuid.uuid4())})

def parallel_transfer(sender, receiver, amount, key):
    response = httpx.post(f"{BASE}/transfers", timeout=60,
        json={"from_account": sender, "to_account": receiver, "amount": str(amount)},
        headers={**HEADERS, "Idempotency-Key": key})
    return response.status_code, response.json().get("transfer_id")

def balances():
    return {a["account_id"]: a["balance"] for a in client.get("/accounts").json()}

def wait_file(file_id, wanted, seconds=45):
    deadline = time.time() + seconds
    while time.time() < deadline:
        response = client.get(f"/files/{file_id}")
        if response.status_code == 200 and response.json()["file"]["status"] in wanted:
            return response.json()
        time.sleep(1)
    pytest.fail(f"File {file_id} did not reach {wanted}")

@pytest.fixture(scope="module")
def wallet():
    return account("sender", 1000), account("receiver", 50)

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["run_id"] == RUN_ID

def test_wallet_transfer_and_idempotency(wallet):
    sender, receiver = wallet
    key = f"test-{uuid.uuid4()}"
    first = transfer(sender, receiver, 25, key)
    second = transfer(sender, receiver, 25, key)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["transfer_id"] == second.json()["transfer_id"]

def test_two_ledger_entries(wallet):
    sender, receiver = wallet
    result = transfer(sender, receiver, 5).json()
    entries = client.get(f"/ledger/{result['transfer_id']}").json()
    assert len(entries) == 2
    assert {e["direction"] for e in entries} == {"DEBIT", "CREDIT"}

def test_insufficient_balance(wallet):
    sender, receiver = wallet
    poor = account("poor", 10)
    response = transfer(poor, receiver, 11)
    assert response.status_code == 409

def test_receipt_is_backed_up(wallet):
    sender, receiver = wallet
    result = transfer(sender, receiver, 3).json()
    file_id = result["receipt"]["file_id"]
    details = wait_file(file_id, {"BACKED_UP"})
    assert details["file"]["file_kind"] == "RECEIPT"
    assert details["backup_job"]["status"] == "VERIFIED"

def test_upload_backup_loss_and_restore():
    content = f"original evidence for {RUN_ID} {uuid.uuid4()}".encode()
    response = client.post(f"/files?owner_name=pytest", files={"file": ("evidence.txt", content)},
                           headers=HEADERS)
    assert response.status_code == 201, response.text
    file_id = response.json()["file_id"]
    wait_file(file_id, {"BACKED_UP"})
    listing = s3.list_objects_v2(Bucket=BUCKET, Prefix=f"originals/{RUN_ID}/{file_id}/")
    original_key = listing["Contents"][0]["Key"]
    s3.delete_object(Bucket=BUCKET, Key=original_key)
    restored = client.post(f"/files/{file_id}/restore", headers=HEADERS)
    assert restored.status_code == 200, restored.text
    downloaded = client.get(f"/files/{file_id}/download/restored")
    assert downloaded.content == content
    assert hashlib.sha256(downloaded.content).hexdigest() == response.json()["sha256"]

def test_last_balance_race(wallet):
    _, receiver = wallet
    sender = account("race", 10)
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(
            lambda i: parallel_transfer(sender, receiver, 10, f"race-{uuid.uuid4()}"), range(10)))
    codes = [r[0] for r in results]
    assert codes.count(201) == 1, codes
    assert set(codes) <= {201, 409}, codes
    assert balances()[sender] == "0.00"

def test_same_key_in_parallel(wallet):
    _, receiver = wallet
    sender = account("idem", 100)
    key = f"same-{uuid.uuid4()}"
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda i: parallel_transfer(sender, receiver, 5, key), range(8)))
    assert len({r[1] for r in results}) == 1, results
    assert [r[0] for r in results].count(201) == 1, results
    assert balances()[sender] == "95.00"

def test_receipt_is_deterministic(wallet):
    sender, receiver = wallet
    result = transfer(sender, receiver, 2).json()
    wait_file(result["receipt"]["file_id"], {"BACKED_UP"})
    check = client.get(f"/transfers/{result['transfer_id']}/receipt/verify").json()
    assert check["deterministic"] is True
    assert check["backup_verified"] is True
    assert check["original_sha256"] == check["catalogue_sha256"]

def test_reconcile_is_correct():
    report = client.get("/reconcile").json()
    assert report["ok"] is True, report
    assert report["total_debit"] == report["total_credit"]
