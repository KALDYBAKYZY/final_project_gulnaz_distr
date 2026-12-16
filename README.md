# Campus Wallet — Wallet, Receipts and Distributed Recovery

Final project, Distributed and Cloud Computing.
Student: **Zhaiylgan Gulnaz**. Run ID: `CWFB-GULNAZ-RUN01`. Final tag: `final`.

Campus Wallet is a small money-transfer system. It keeps money correct when requests repeat, run at the same time, or when a database node or a worker crashes.

- Atomic wallet with a double-entry ledger
- Idempotent transfers, safe under concurrency
- Deterministic receipts with backup and restore (endterm subsystem, still working)
- 3-node YugabyteDB cluster (Raft) with failure experiments
- Background workers with lease-based crash recovery
- Local deployment with Docker Compose and persistent volumes

## Deliverables

| What | Where |
|---|---|
| Final report | `report/Zhaiylgan_Gulnaz_Final_Report.pdf` (and `.docx`) |
| Final slides | `slides/Zhaiylgan_Gulnaz_Final_Slides.pdf` |
| All commands, step by step (B0–B9) | `DEMO.md` |
| Evidence of every run | `evidence/final/` |
| Run manifest | `evidence/final/run_manifest.txt` |
| Contribution record | `WORKLOG.md` |
| Endterm deliverables | tag `endterm` (report, slides and evidence of the endterm pre-defense) |

## Architecture

| Service | Role |
|---|---|
| `api` | FastAPI. Accounts, transfers, ledger, reconciliation, files, receipt verify, restore. |
| `yb1`, `yb2`, `yb3` | YugabyteDB 2026.1.3.2 (YSQL). Raft replication, replication factor 3. |
| `minio` | S3-compatible storage. Private bucket `campus-wallet-gulnaz`. |
| `backup-worker-1`, `backup-worker-2` | Build receipts, claim backup jobs with a lease, copy and verify SHA-256. |

```
Client ──HTTP──> API ──one SQL transaction──> YugabyteDB yb1 / yb2 / yb3 (Raft, RF 3)
                  └──S3 API──> MinIO (originals/, backups/, restored/)
Workers ──claim jobs──> YugabyteDB      Workers ──copy + verify──> MinIO
```

## Key design decisions

- **Atomicity:** one transaction locks both accounts (`FOR UPDATE`, fixed order), checks the balance, updates both balances, inserts the transfer, two ledger entries (DEBIT + CREDIT) and a `PENDING` receipt row, then commits. Any error rolls back everything.
- **Idempotency:** `UNIQUE(run_id, idempotency_key)`. A repeated key returns the first transfer with HTTP 200. A new transfer returns 201.
- **Concurrency:** row locks make balance checks run one by one. On a serialization error (40001) or a lost node the API retries for up to 20 s. Retry is safe because of the idempotency key.
- **Multi-host DB URL:** `yb1:5433,yb2:5433,yb3:5433`, connect timeout 3 s, statement timeout 10 s.
- **Deterministic receipts:** built only from the ledger, sorted JSON, no time. `GET /transfers/{id}/receipt/verify` rebuilds and compares hashes.
- **Worker leases:** a job is claimed with `lease_until = now() + 15 s`. An expired lease can be claimed again. Completion needs `WHERE worker_id = <me>`, so a stale worker cannot finish twice.
- **Reconciliation:** `GET /reconcile` checks 6 rules: DEBIT + CREDIT per transfer, total DEBIT = total CREDIT, balance = initial + credits − debits, no negative balance, money conserved, every transfer has a receipt.

## Quick start

```bash
cp .env.example .env
```

Set `ADMIN_TOKEN`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` in `.env`. Do not commit `.env`.

```bash
set -a; source .env; set +a
export AWS_ENDPOINT_URL=http://localhost:9000 AWS_DEFAULT_REGION=us-east-1
docker compose up -d minio
aws s3api create-bucket --bucket "$S3_BUCKET"
docker compose up -d yb1
docker compose up -d yb2 && sleep 30 && docker compose up -d yb3 && sleep 60
docker compose up -d --build api backup-worker-1 backup-worker-2
curl http://localhost:8000/health
```

Full commands for every step (cluster, transfer, race test, receipt restore, worker crash, node failure, redeploy, load test) are in **`DEMO.md`**.

UIs: yugabyted http://localhost:15433 · master http://localhost:17000 · MinIO http://localhost:9001 · API http://localhost:8000/docs

## API

| Method | Route | Auth |
|---|---|---|
| GET | `/health` | no |
| POST | `/accounts` | `X-Admin-Token` |
| GET | `/accounts` | no |
| POST | `/transfers` (header `Idempotency-Key`) | `X-Admin-Token` |
| GET | `/transfers/{id}`, `/transfers/{id}/receipt/verify` | no |
| GET | `/ledger/{transfer_id}` | no |
| GET | `/reconcile` | no |
| POST | `/files?owner_name=…` | `X-Admin-Token` |
| GET | `/files`, `/files/{id}`, `/files/{id}/download/{original\|backup\|restored}` | no |
| POST | `/files/{id}/restore` | `X-Admin-Token` |

## Tests and scripts

```bash
docker compose exec api pytest -v tests/
docker compose exec -T api python scripts/race_test.py
docker compose exec -T api python scripts/probe_writes.py 240
./scripts/load_levels.sh
```

## Results (my runs, 16 December 2026)

| Check | Result |
|---|---|
| Cluster | RF 1 → RF 3, 3 masters, 3 tablet servers ALIVE, 33 tablet peers / 11 leaders |
| First transfer | 201, DEBIT 75.50 + CREDIT 75.50, alice 424.50, bob 175.50 |
| Rollback | 409, row counts unchanged (1 / 2 / 1) |
| Same key again | 200, same transfer_id |
| Last-balance race | 20 parallel: 1 × 201, 19 × 409, balance 0.00 |
| Same key in parallel | 20 parallel: one transfer_id |
| Receipt restore | SHA-256 `a8781424…26776093` original = backup = restored = rebuilt |
| Worker lease | takeover after 15.8 s, attempts 2, late completion ignored |
| Kill 1 of 3 nodes | writes paused 18.4 s, then continued |
| Kill 2 of 3 nodes | no majority, writes stopped 48.4 s |
| Recovery | writes back 6.1 s after restart, reconcile ok |
| Integration suite | 10 passed |
| Redeploy | data survived, 101 880.00 before = after |
| Security | `.env` ignored, anonymous S3 GET → 403 |
| Load | low 22.05 req/s, medium 20.88, high 19.45, 0 errors |

## My changes to the reference code

Endterm:
- `yb1` host port `5433` → `15434` (port was busy on my Mac).
- `user: root` for YugabyteDB containers (volume permission error).

Final project:
- `DATABASE_URL` lists all 3 nodes; connect and statement timeouts in `app/db.py`.
- Retry loop and HTTP 200 for a repeated key in `POST /transfers`.
- New endpoints `GET /reconcile` and `GET /transfers/{id}/receipt/verify`.
- `app/receipts.py`: one receipt builder shared by the worker and the API.
- Column `accounts.initial_balance` for reconciliation.
- Worker logs claim, attempts and worker id.
- Master UI port `17000` (7000 is used by macOS AirPlay).
- New scripts `race_test.py`, `probe_writes.py`, `load_levels.sh`; 4 new tests.

## Limitations

- One laptop, one zone: survives one node failure, not a disk or machine loss.
- Original and backup are in one bucket on the same disk.
- About 20 transfers/s on one hot account; no connection pool, one Uvicorn process.
- Receipts lag behind transfers under heavy load (2 workers).
- Database and S3 are not one transaction; an orphan object is possible after a crash.
- A reused key with a different amount returns the first transfer (no 409).
- Basic security: one admin token, no TLS, YugabyteDB runs as root.

## References

- YugabyteDB docs: https://docs.yugabyte.com/latest/explore/fault-tolerance/handling-zone-failures
- YugabyteDB replication: https://docs.yugabyte.com/latest/architecture/docdb-replication/replication/
- MinIO docs: https://min.io/docs/minio/linux/index.html
- Course: "Campus Wallet, Receipt Backup and Recovery — Full Lab Tutorial" (CSS4004)

## AI use

I used Claude (Anthropic) to explain the lab, to write the final-project code changes and scripts, and to draft the README, report and slides. I ran every command myself on my laptop. All numbers come from my own runs and are saved in `evidence/final/`. I can explain and modify every file.