import hashlib
import random
import time
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal

import psycopg
from fastapi import FastAPI, File, Header, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .config import settings
from .db import connect, init_db, money
from .receipts import build_receipt
from .storage import copy_object, delete_object, get_bytes, put_bytes, s3

@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield

app = FastAPI(title="Campus Wallet and File Recovery Lab", lifespan=lifespan)
MAX_FILE_BYTES = 5 * 1024 * 1024
TRANSFER_RETRY_SECONDS = 20

class AccountIn(BaseModel):
    owner_name: str = Field(min_length=1, max_length=60)
    initial_balance: Decimal = Field(ge=0, le=999999)

class TransferIn(BaseModel):
    from_account: uuid.UUID
    to_account: uuid.UUID
    amount: Decimal = Field(gt=0, le=100000, decimal_places=2)

def require_admin(x_admin_token: str | None):
    if x_admin_token != settings.admin_token:
        raise HTTPException(status_code=401, detail="Valid X-Admin-Token is required")

def public_file(row):
    return {
        "file_id": str(row["file_id"]),
        "run_id": row["run_id"],
        "owner_name": row["owner_name"],
        "original_name": row["original_name"],
        "file_kind": row["file_kind"],
        "transfer_id": str(row["transfer_id"]) if row["transfer_id"] else None,
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
        "status": row["status"],
    }

def public_transfer(row, receipt=None):
    return {
        "transfer_id": str(row["transfer_id"]),
        "run_id": row["run_id"],
        "idempotency_key": row["idempotency_key"],
        "from_account": str(row["from_account"]),
        "to_account": str(row["to_account"]),
        "amount": money(row["amount"]),
        "status": row["status"],
        "receipt": public_file(receipt) if receipt else None,
    }

def get_transfer_with_receipt(transfer_id):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM transfers WHERE transfer_id=%s", (transfer_id,))
        transfer = cur.fetchone()
        if not transfer:
            raise HTTPException(404, "Transfer not found")
        cur.execute("SELECT * FROM files WHERE transfer_id=%s", (transfer_id,))
        return public_transfer(transfer, cur.fetchone())

@app.get("/health")
def health():
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            cur.fetchone()
        s3.head_bucket(Bucket=settings.s3_bucket)
        return {"status": "ok", "run_id": settings.run_id}
    except Exception as exc:
        raise HTTPException(503, f"Dependency unavailable: {type(exc).__name__}")

@app.post("/accounts", status_code=201)
def create_account(body: AccountIn, x_admin_token: str | None = Header(default=None)):
    require_admin(x_admin_token)
    account_id = uuid.uuid4()
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO accounts(account_id,run_id,owner_name,balance,initial_balance) "
                "VALUES (%s,%s,%s,%s,%s)",
                (account_id, settings.run_id, body.owner_name, body.initial_balance,
                 body.initial_balance),
            )
            conn.commit()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "This owner_name already exists in this run")
    return {"account_id": str(account_id), "owner_name": body.owner_name,
            "balance": money(body.initial_balance), "run_id": settings.run_id}

@app.get("/accounts")
def list_accounts():
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM accounts WHERE run_id=%s ORDER BY owner_name", (settings.run_id,))
        return [{"account_id": str(r["account_id"]), "owner_name": r["owner_name"],
                 "balance": money(r["balance"])} for r in cur.fetchall()]

def transfer_view(cur, row):
    cur.execute("SELECT * FROM files WHERE transfer_id=%s", (row["transfer_id"],))
    return public_transfer(row, cur.fetchone())

def find_transfer(cur, idempotency_key):
    cur.execute("SELECT * FROM transfers WHERE run_id=%s AND idempotency_key=%s",
                (settings.run_id, idempotency_key))
    return cur.fetchone()

def run_transfer(body, idempotency_key):
    with connect() as conn, conn.cursor() as cur:
        existing = find_transfer(cur, idempotency_key)
        if existing:
            return transfer_view(cur, existing), False

        cur.execute("SELECT * FROM accounts WHERE account_id IN (%s,%s) AND run_id=%s "
                    "ORDER BY account_id FOR UPDATE",
                    (body.from_account, body.to_account, settings.run_id))
        rows = cur.fetchall()
        if len(rows) != 2:
            raise HTTPException(404, "Sender or receiver account not found")
        accounts = {r["account_id"]: r for r in rows}
        sender = accounts[body.from_account]
        if sender["balance"] < body.amount:
            raise HTTPException(409, "Insufficient balance")

        transfer_id, file_id = uuid.uuid4(), uuid.uuid4()
        try:
            cur.execute("UPDATE accounts SET balance=balance-%s WHERE account_id=%s",
                        (body.amount, body.from_account))
            cur.execute("UPDATE accounts SET balance=balance+%s WHERE account_id=%s",
                        (body.amount, body.to_account))
            cur.execute(
                "INSERT INTO transfers(transfer_id,run_id,idempotency_key,"
                "from_account,to_account,amount,status) "
                "VALUES (%s,%s,%s,%s,%s,%s,'RECEIPT_PENDING')",
                (transfer_id, settings.run_id, idempotency_key, body.from_account,
                 body.to_account, body.amount),
            )
            for account_id, direction in [(body.from_account, "DEBIT"), (body.to_account, "CREDIT")]:
                cur.execute("INSERT INTO ledger_entries(entry_id,transfer_id,"
                            "account_id,direction,amount) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (uuid.uuid4(), transfer_id, account_id, direction, body.amount))
            cur.execute(
                "INSERT INTO files(file_id,run_id,owner_name,original_name,"
                "file_kind,transfer_id,status) "
                "VALUES (%s,%s,%s,%s,'RECEIPT',%s,'PENDING')",
                (file_id, settings.run_id, "wallet-service",
                 f"receipt-{transfer_id}.json", transfer_id),
            )
            conn.commit()
        except psycopg.errors.UniqueViolation:
            conn.rollback()
            return transfer_view(cur, find_transfer(cur, idempotency_key)), False
        cur.execute("SELECT * FROM transfers WHERE transfer_id=%s", (transfer_id,))
        return transfer_view(cur, cur.fetchone()), True

@app.post("/transfers", status_code=201)
def transfer(body: TransferIn, response: Response,
             idempotency_key: str = Header(alias="Idempotency-Key"),
             x_admin_token: str | None = Header(default=None)):
    require_admin(x_admin_token)
    if body.from_account == body.to_account:
        raise HTTPException(422, "Sender and receiver must be different")
    if not 3 <= len(idempotency_key) <= 100:
        raise HTTPException(422, "Idempotency-Key must contain 3–100 characters")

    deadline = time.monotonic() + TRANSFER_RETRY_SECONDS
    attempt = 0
    while True:
        attempt += 1
        try:
            result, created = run_transfer(body, idempotency_key)
            break
        except psycopg.OperationalError as exc:
            if time.monotonic() >= deadline:
                raise HTTPException(503, f"Database busy or unavailable: {type(exc).__name__}")
            time.sleep(min(1.0, 0.05 * 2 ** attempt) + random.uniform(0, 0.05))
    response.headers["X-Transfer-Attempts"] = str(attempt)
    if not created:
        response.status_code = 200
    return result

@app.get("/transfers/{transfer_id}")
def read_transfer(transfer_id: uuid.UUID):
    return get_transfer_with_receipt(transfer_id)

def object_sha256(key):
    if not key:
        return None
    try:
        return hashlib.sha256(get_bytes(key)).hexdigest()
    except Exception:
        return None

@app.get("/transfers/{transfer_id}/receipt/verify")
def verify_receipt(transfer_id: uuid.UUID):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM files WHERE transfer_id=%s AND run_id=%s",
                    (transfer_id, settings.run_id))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "Receipt not found")
        if not row["original_key"]:
            raise HTTPException(409, "Receipt is not generated yet")
        rebuilt = build_receipt(cur, transfer_id)
    rebuilt_sha = hashlib.sha256(rebuilt).hexdigest()
    backup_sha = object_sha256(row["backup_key"])
    return {
        "transfer_id": str(transfer_id),
        "file_id": str(row["file_id"]),
        "status": row["status"],
        "catalogue_sha256": row["sha256"],
        "rebuilt_sha256": rebuilt_sha,
        "original_sha256": object_sha256(row["original_key"]),
        "backup_sha256": backup_sha,
        "restored_sha256": object_sha256(row["restored_key"]),
        "deterministic": rebuilt_sha == row["sha256"],
        "backup_verified": backup_sha == row["sha256"],
    }

@app.get("/reconcile")
def reconcile():
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT t.transfer_id FROM transfers t "
            "LEFT JOIN ledger_entries l ON l.transfer_id=t.transfer_id "
            "WHERE t.run_id=%s "
            "GROUP BY t.transfer_id,t.amount,t.from_account,t.to_account "
            "HAVING COUNT(l.entry_id)<>2 "
            "OR COALESCE(SUM(CASE WHEN l.direction='DEBIT' AND l.account_id=t.from_account "
            "THEN l.amount END),0)<>t.amount "
            "OR COALESCE(SUM(CASE WHEN l.direction='CREDIT' AND l.account_id=t.to_account "
            "THEN l.amount END),0)<>t.amount",
            (settings.run_id,),
        )
        bad_transfers = [str(r["transfer_id"]) for r in cur.fetchall()]
        cur.execute(
            "SELECT COUNT(*) AS transfers, "
            "COALESCE((SELECT SUM(l.amount) FROM ledger_entries l JOIN transfers t "
            "ON t.transfer_id=l.transfer_id WHERE t.run_id=%s AND l.direction='DEBIT'),0) AS debit, "
            "COALESCE((SELECT SUM(l.amount) FROM ledger_entries l JOIN transfers t "
            "ON t.transfer_id=l.transfer_id WHERE t.run_id=%s AND l.direction='CREDIT'),0) AS credit "
            "FROM transfers WHERE run_id=%s",
            (settings.run_id, settings.run_id, settings.run_id),
        )
        totals = cur.fetchone()
        cur.execute(
            "SELECT a.account_id,a.owner_name,a.balance,a.initial_balance,"
            "COALESCE(SUM(CASE WHEN l.direction='CREDIT' THEN l.amount "
            "ELSE -l.amount END),0) AS net "
            "FROM accounts a LEFT JOIN ledger_entries l ON l.account_id=a.account_id "
            "WHERE a.run_id=%s "
            "GROUP BY a.account_id,a.owner_name,a.balance,a.initial_balance",
            (settings.run_id,),
        )
        accounts = cur.fetchall()
        cur.execute(
            "SELECT COUNT(*) AS missing FROM transfers t WHERE t.run_id=%s "
            "AND NOT EXISTS (SELECT 1 FROM files f WHERE f.transfer_id=t.transfer_id)",
            (settings.run_id,),
        )
        receipts_missing = cur.fetchone()["missing"]
        cur.execute(
            "SELECT status, COUNT(*) AS n FROM files WHERE run_id=%s AND file_kind='RECEIPT' "
            "GROUP BY status",
            (settings.run_id,),
        )
        receipt_status = {r["status"]: r["n"] for r in cur.fetchall()}

    mismatched = [{"account_id": str(a["account_id"]), "owner_name": a["owner_name"],
                   "balance": money(a["balance"]),
                   "expected": money(a["initial_balance"] + a["net"])}
                  for a in accounts if a["balance"] != a["initial_balance"] + a["net"]]
    negative = [str(a["account_id"]) for a in accounts if a["balance"] < 0]
    total_balance = sum((a["balance"] for a in accounts), Decimal("0"))
    total_initial = sum((a["initial_balance"] for a in accounts), Decimal("0"))
    checks = {
        "every_transfer_has_debit_and_credit": not bad_transfers,
        "total_debit_equals_total_credit": totals["debit"] == totals["credit"],
        "every_balance_matches_ledger": not mismatched,
        "no_negative_balance": not negative,
        "money_is_conserved": total_balance == total_initial,
        "every_transfer_has_receipt": receipts_missing == 0,
    }
    return {
        "run_id": settings.run_id,
        "ok": all(checks.values()),
        "checks": checks,
        "accounts": len(accounts),
        "transfers": totals["transfers"],
        "total_debit": money(totals["debit"]),
        "total_credit": money(totals["credit"]),
        "total_balance": money(total_balance),
        "total_initial_balance": money(total_initial),
        "receipt_status": receipt_status,
        "bad_transfers": bad_transfers,
        "mismatched_accounts": mismatched,
        "negative_accounts": negative,
    }

@app.get("/ledger/{transfer_id}")
def read_ledger(transfer_id: uuid.UUID):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM ledger_entries WHERE transfer_id=%s "
                    "ORDER BY direction", (transfer_id,))
        rows = cur.fetchall()
        if not rows:
            raise HTTPException(404, "No ledger entries found")
        return [{"entry_id": str(r["entry_id"]), "account_id": str(r["account_id"]),
                 "direction": r["direction"], "amount": money(r["amount"])} for r in rows]

@app.post("/files", status_code=201)
async def upload_file(owner_name: str = "student", file: UploadFile = File(...),
                      x_admin_token: str | None = Header(default=None)):
    require_admin(x_admin_token)
    data = await file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "Maximum file size is 5 MiB")
    if not data:
        raise HTTPException(422, "Empty files are not allowed")
    file_id = uuid.uuid4()
    key = f"originals/{settings.run_id}/{file_id}/{file.filename}"
    digest = put_bytes(key, data)
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO files(file_id,run_id,owner_name,original_name,"
                "file_kind,original_key,sha256,size_bytes,status) "
                "VALUES (%s,%s,%s,%s,'UPLOAD',%s,%s,%s,'UPLOADED')",
                (file_id, settings.run_id, owner_name, file.filename, key, digest, len(data)),
            )
            cur.execute("INSERT INTO backup_jobs(job_id,file_id,status) VALUES (%s,%s,'PENDING')",
                        (uuid.uuid4(), file_id))
            conn.commit()
    except Exception:
        delete_object(key)
        raise
    return {"file_id": str(file_id), "sha256": digest, "status": "UPLOADED", "run_id": settings.run_id}

@app.get("/files")
def list_files():
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM files WHERE run_id=%s ORDER BY created_at DESC", (settings.run_id,))
        return [public_file(r) for r in cur.fetchall()]

@app.get("/files/{file_id}")
def file_details(file_id: uuid.UUID):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM files WHERE file_id=%s AND run_id=%s", (file_id, settings.run_id))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "File not found")
        cur.execute("SELECT status,worker_id,attempts,last_error "
                    "FROM backup_jobs WHERE file_id=%s", (file_id,))
        return {"file": public_file(row), "backup_job": cur.fetchone()}

@app.get("/files/{file_id}/download/{copy_kind}")
def download_file(file_id: uuid.UUID, copy_kind: str):
    if copy_kind not in {"original", "backup", "restored"}:
        raise HTTPException(422, "copy_kind must be original, backup, or restored")
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM files WHERE file_id=%s AND run_id=%s", (file_id, settings.run_id))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "File not found")
    key = row[f"{copy_kind}_key"]
    if not key:
        raise HTTPException(404, f"No {copy_kind} copy is available")
    response = s3.get_object(Bucket=settings.s3_bucket, Key=key)
    return StreamingResponse(response["Body"].iter_chunks(), media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{row["original_name"]}"'})

@app.post("/files/{file_id}/restore")
def restore_file(file_id: uuid.UUID, x_admin_token: str | None = Header(default=None)):
    require_admin(x_admin_token)
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT f.*,j.status AS job_status FROM files f "
                    "JOIN backup_jobs j ON j.file_id=f.file_id "
                    "WHERE f.file_id=%s AND f.run_id=%s", (file_id, settings.run_id))
        row = cur.fetchone()
        if not row:
            raise HTTPException(404, "File or backup job not found")
        if row["job_status"] != "VERIFIED" or not row["backup_key"]:
            raise HTTPException(409, "A verified backup is required")
        restored_key = f"restored/{settings.run_id}/{file_id}/{row['original_name']}"
        copy_object(row["backup_key"], restored_key)
        restored = get_bytes(restored_key)
        if hashlib.sha256(restored).hexdigest() != row["sha256"]:
            raise HTTPException(500, "Restored checksum does not match catalogue")
        cur.execute("UPDATE files SET restored_key=%s,status='RESTORED',"
                    "updated_at=now() WHERE file_id=%s",
                    (restored_key, file_id))
        conn.commit()
    return {"file_id": str(file_id), "status": "RESTORED", "restored_key": restored_key,
            "sha256": row["sha256"]}
