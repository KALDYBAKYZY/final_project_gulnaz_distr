# Campus Wallet — Final Project: all commands, step by step (B0–B9)

How to use this file:
- Run one block at a time in a terminal and wait until it ends.
- Every output is saved to `evidence/final/` with `tee`.
- Run everything in the project folder. If you open a new terminal window, run block **B0.3** again first.

---

## B0. Setup (once)

### B0.1 Get the code

```bash
git clone https://github.com/KALDYBAKYZY/final_project_gulnaz_distr.git
cd final_project_gulnaz_distr
git checkout final
cp .env.example .env
```

Set `ADMIN_TOKEN`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` in `.env`. Do not commit `.env`.

### B0.2 Check `.env`

The API must know all 3 nodes. The `cluster` profile must be on.

```bash
sed -i '' 's#^DATABASE_URL=.*#DATABASE_URL=postgresql://yugabyte:yugabyte@yb1:5433,yb2:5433,yb3:5433/yugabyte#' .env
grep -q '^COMPOSE_PROFILES=' .env || echo 'COMPOSE_PROFILES=cluster' >> .env
grep -E '^(DATABASE_URL|COMPOSE_PROFILES|RUN_ID|S3_BUCKET)=' .env
```

### B0.3 Variables and helpers (in every new terminal window)

```bash
set -a; source .env; set +a
export AWS_ENDPOINT_URL=http://localhost:9000
export AWS_DEFAULT_REGION=us-east-1
export M=yb1:7100,yb2:7100,yb3:7100
mkdir -p evidence/final
j() { python3 -c "import sys,json; d=json.load(sys.stdin); print(d$1)"; }
acc() { curl -s -X POST localhost:8000/accounts -H "X-Admin-Token: $ADMIN_TOKEN" -H 'Content-Type: application/json' -d "{\"owner_name\":\"$1\",\"initial_balance\":\"$2\"}"; }
pay() { curl -s -o /tmp/tr.json -D /tmp/tr.h -X POST localhost:8000/transfers -H "X-Admin-Token: $ADMIN_TOKEN" -H "Idempotency-Key: $4" -H 'Content-Type: application/json' -d "{\"from_account\":\"$1\",\"to_account\":\"$2\",\"amount\":\"$3\"}"; head -1 /tmp/tr.h; grep -i x-transfer-attempts /tmp/tr.h; python3 -m json.tool /tmp/tr.json; }
balances() { curl -s localhost:8000/accounts | python3 -m json.tool; }
sql() { docker compose exec -T ${DBNODE:-yb1} bin/ysqlsh -h ${DBNODE:-yb1} -U yugabyte -c "$1"; }
```

What they do:
- `j` — prints one field from JSON.
- `acc name amount` — creates an account.
- `pay from to amount key` — makes a transfer and prints the HTTP code, the number of attempts and the response.
- `balances` — prints all balances.
- `sql "query"` — runs SQL in YugabyteDB.

### B0.4 Clean start

⚠️ This command deletes the old Docker data (database and MinIO from the endterm). The endterm evidence is in Git (tag `endterm`), so it is safe. The new column `initial_balance` needs a new database.

```bash
docker compose --profile cluster down -v
docker compose build
```

---

## B1. YugabyteDB: 1 node → 3 nodes

```bash
docker compose up -d minio
sleep 5
aws s3api create-bucket --bucket "$S3_BUCKET"
docker compose up -d yb1
until docker compose exec yb1 postgres/bin/pg_isready -U yugabyte -h yb1; do sleep 2; done
docker compose exec -T yb1 bin/yugabyted status --base_dir=/home/yugabyte/yb_data | tee evidence/final/b1-1-single-node.txt
```

Expected: 1 node, Replication Factor = 1.

Add 2 nodes:

```bash
docker compose up -d yb2
sleep 30
docker compose up -d yb3
sleep 60
docker compose exec -T yb1 bin/yugabyted status --base_dir=/home/yugabyte/yb_data | tee evidence/final/b1-2-three-nodes.txt
docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_all_masters | tee evidence/final/b1-3-cluster.txt
docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_all_tablet_servers | tee -a evidence/final/b1-3-cluster.txt
docker compose exec -T yb1 bin/yb-admin -master_addresses $M get_universe_config | tee -a evidence/final/b1-3-cluster.txt
sql "SELECT host, node_type, cloud, region, zone FROM yb_servers();" | tee -a evidence/final/b1-3-cluster.txt
```

Expected: 3 tablet servers ALIVE, 3 masters, `numReplicas: 3`. yugabyted sets RF = 3 when the third node joins.

Start the application:

```bash
docker compose up -d api
until curl -sf localhost:8000/health; do sleep 3; done; echo
docker compose up -d backup-worker-1 backup-worker-2
sleep 5
docker compose ps | tee evidence/final/b1-4-compose-ps.txt
```

Tablet leaders (the tables already exist). Wait a few minutes so the load balancer can move the leaders, then run:

```bash
for t in accounts transfers ledger_entries; do echo "== $t"; docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte $t; done | tee evidence/final/b1-6-tablet-leaders-balanced.txt
```

Web UIs (screenshots are in the report):
- http://localhost:15433 — yugabyted UI: 3 nodes, RF 3
- http://localhost:17000/tablet-servers — master UI: 3 tablet servers and their leaders

---

## B2. Accounts and the first transfer (atomic, double-entry)

```bash
acc alice 500.00 | tee /tmp/alice.json; echo
acc bob 100.00 | tee /tmp/bob.json; echo
export ALICE=$(j '["account_id"]' < /tmp/alice.json)
export BOB=$(j '["account_id"]' < /tmp/bob.json)
balances | tee evidence/final/b2-1-accounts-before.txt
```

Transfer:

```bash
pay $ALICE $BOB 75.50 demo-transfer-001 | tee evidence/final/b2-2-transfer.txt
export T1=$(j '["transfer_id"]' < /tmp/tr.json)
curl -s localhost:8000/ledger/$T1 | python3 -m json.tool | tee evidence/final/b2-3-ledger.txt
balances | tee evidence/final/b2-4-accounts-after.txt
```

Expected: HTTP 201, 2 ledger entries (DEBIT alice, CREDIT bob), alice 424.50, bob 175.50.

Rollback: a transfer without enough money changes **nothing**:

```bash
sql "SELECT (SELECT count(*) FROM transfers) AS transfers, (SELECT count(*) FROM ledger_entries) AS ledger, (SELECT count(*) FROM files) AS files;" | tee evidence/final/b2-5-rollback.txt
pay $ALICE $BOB 99999.00 demo-too-big | tee -a evidence/final/b2-5-rollback.txt
sql "SELECT (SELECT count(*) FROM transfers) AS transfers, (SELECT count(*) FROM ledger_entries) AS ledger, (SELECT count(*) FROM files) AS files;" | tee -a evidence/final/b2-5-rollback.txt
balances | tee -a evidence/final/b2-5-rollback.txt
```

Expected: HTTP 409. Row counts before and after are the same. Balances did not change.

---

## B3. Idempotency and the race test

The same key again:

```bash
pay $ALICE $BOB 75.50 demo-transfer-001 | tee evidence/final/b3-1-same-key.txt
echo "first transfer_id: $T1"
balances | tee -a evidence/final/b3-1-same-key.txt
```

Expected: HTTP **200** (not 201), the same `transfer_id`, balances did not change.

Race for the last balance + one key in parallel:

```bash
docker compose exec -T api python scripts/race_test.py | tee evidence/final/b3-2-race.txt
```

Expected: `RACE TEST PASSED` (1 × 201, 19 × 409, sender 0.00) and `IDEMPOTENCY TEST PASSED` (one transfer_id).

Reconciliation:

```bash
curl -s localhost:8000/reconcile | python3 -m json.tool | tee evidence/final/b3-3-reconcile.txt
```

Expected: `"ok": true`, all checks are true.

---

## B4. Receipt and its backup

```bash
sleep 5
curl -s localhost:8000/transfers/$T1 | python3 -m json.tool | tee evidence/final/b4-1-transfer-with-receipt.txt
export RFID=$(curl -s localhost:8000/transfers/$T1 | j '["receipt"]["file_id"]')
curl -s localhost:8000/files/$RFID | python3 -m json.tool | tee -a evidence/final/b4-1-transfer-with-receipt.txt
curl -s localhost:8000/transfers/$T1/receipt/verify | python3 -m json.tool | tee evidence/final/b4-2-verify.txt
```

Expected: transfer `RECEIPT_READY`, receipt `BACKED_UP`, job `VERIFIED`, `deterministic: true`, `backup_verified: true`. All hashes are the same.

The receipt and the objects in MinIO:

```bash
curl -s localhost:8000/files/$RFID/download/original -o evidence/final/receipt-original.json
cat evidence/final/receipt-original.json
aws s3 ls s3://$S3_BUCKET/ --recursive | grep -E "$T1|$RFID" | tee evidence/final/b4-3-s3-objects.txt
```

Lose the original receipt → restore it:

```bash
docker compose exec -T api python scripts/simulate_loss.py "originals/$RUN_ID/receipts/$T1.json" | tee evidence/final/b4-4-receipt-restore.txt
aws s3api head-object --bucket "$S3_BUCKET" --key "originals/$RUN_ID/receipts/$T1.json" 2>&1 | tee -a evidence/final/b4-4-receipt-restore.txt
curl -s -X POST localhost:8000/files/$RFID/restore -H "X-Admin-Token: $ADMIN_TOKEN" | python3 -m json.tool | tee -a evidence/final/b4-4-receipt-restore.txt
curl -s localhost:8000/files/$RFID/download/restored -o evidence/final/receipt-restored.json
shasum -a 256 evidence/final/receipt-original.json evidence/final/receipt-restored.json | tee -a evidence/final/b4-4-receipt-restore.txt
cmp evidence/final/receipt-original.json evidence/final/receipt-restored.json && echo 'RECEIPT RESTORE PASSED' | tee -a evidence/final/b4-4-receipt-restore.txt
curl -s localhost:8000/transfers/$T1/receipt/verify | python3 -m json.tool | tee -a evidence/final/b4-4-receipt-restore.txt
```

Expected: head-object → 404, restore → RESTORED, both hashes are the same, `RECEIPT RESTORE PASSED`. In verify, `original_sha256` is `null` and `restored_sha256` equals the catalogue hash.

MinIO console (screenshots are in the report): http://localhost:9001 → bucket → `originals/.../receipts/`, `backups/`, `restored/`.

---

## B5. A worker hangs in the middle of a job → another worker takes it (lease)

First, all old jobs must be finished:

```bash
curl -s localhost:8000/reconcile | j '["receipt_status"]'
```

There must be only `BACKED_UP` and `RESTORED`. If you see `PENDING` or `UPLOADED`, wait 10 seconds and check again.

Make the workers slow (20 s per job, lease = 15 s):

```bash
export WORKER_DELAY_SECONDS=20
docker compose up -d backup-worker-1 backup-worker-2
docker compose stop backup-worker-2
printf 'Lease recovery test for %s\n' "$RUN_ID" > evidence/final/lease-test.txt
curl -s -X POST "localhost:8000/files?owner_name=lease" -H "X-Admin-Token: $ADMIN_TOKEN" -F "file=@evidence/final/lease-test.txt" | tee /tmp/lease.json; echo
export LFID=$(j '["file_id"]' < /tmp/lease.json)
sleep 4
docker compose logs --tail 3 backup-worker-1 | tee evidence/final/b5-1-claimed.txt
```

Expected: `job claimed ... attempts=1 worker=worker-1`.

Freeze worker-1 in the middle of the job and start worker-2:

```bash
echo "$(date +%H:%M:%S) pause worker-1" | tee evidence/final/b5-timeline.txt
docker compose pause backup-worker-1
curl -s localhost:8000/files/$LFID | python3 -m json.tool | tee evidence/final/b5-2-running.txt
echo "$(date +%H:%M:%S) start worker-2" | tee -a evidence/final/b5-timeline.txt
docker compose start backup-worker-2
sleep 45
curl -s localhost:8000/files/$LFID | python3 -m json.tool | tee evidence/final/b5-3-reclaimed.txt
```

Expected: first `RUNNING, worker-1, attempts 1`. Then `VERIFIED, worker-2, attempts 2`.

Unfreeze worker-1. It tries to finish the old job, but the database refuses:

```bash
echo "$(date +%H:%M:%S) unpause worker-1" | tee -a evidence/final/b5-timeline.txt
docker compose unpause backup-worker-1
sleep 25
docker compose logs backup-worker-1 | grep -E "claimed|verified|ignored" | tail -5 | tee evidence/final/b5-4-logs.txt
docker compose logs backup-worker-2 | grep -E "claimed|verified" | grep -E "$LFID" | tee -a evidence/final/b5-4-logs.txt
```

Expected in the worker-1 log: `completion ignored because another worker owns job=...`. This prevents double completion.

Option with a real crash (also good for the live demo): use `docker compose kill backup-worker-1` instead of `pause`, then `docker compose start backup-worker-1`.

Back to normal speed:

```bash
export WORKER_DELAY_SECONDS=0
docker compose up -d backup-worker-1 backup-worker-2
```

---

## B6. YugabyteDB node failures (Raft)

You need **2 terminal windows**. In both, `cd` to the project folder and run block **B0.3**.

**Window 1** — probe: one transfer every 0.5 s for 6 minutes:

```bash
docker compose exec -T api python scripts/probe_writes.py 360 | tee evidence/final/b6-probe.txt
```

**Window 2** — failures. Run the blocks one by one and watch window 1.

Leaders before the failure:

```bash
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_all_masters | tee evidence/final/b6-1-before.txt
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte accounts | tee -a evidence/final/b6-1-before.txt
sleep 20
```

**1 node fails** (hard crash of yb1):

```bash
echo "$(date +%H:%M:%S) kill yb1" | tee evidence/final/b6-timeline.txt
docker compose kill yb1
sleep 40
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_all_tablet_servers | tee evidence/final/b6-2-one-node-down.txt
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte accounts | tee -a evidence/final/b6-2-one-node-down.txt
curl -s localhost:8000/reconcile | j '["ok"]' | tee -a evidence/final/b6-2-one-node-down.txt
```

Expected: the yb1 heartbeat delay grows (the master marks it DEAD only after a longer timeout), leaders move to yb2/yb3, window 1 shows mostly `OK`, reconcile is `True`.

**2 nodes fail** (no majority any more):

```bash
echo "$(date +%H:%M:%S) kill yb2" | tee -a evidence/final/b6-timeline.txt
docker compose kill yb2
sleep 40
curl -s -m 15 -o /dev/null -w "health HTTP %{http_code}\n" localhost:8000/health | tee evidence/final/b6-3-two-nodes-down.txt
```

Expected: window 1 shows `FAIL` (503 or ReadTimeout). One node out of three is not a majority, so Raft cannot elect a leader.

**Recovery:**

```bash
echo "$(date +%H:%M:%S) start yb1 yb2" | tee -a evidence/final/b6-timeline.txt
docker compose start yb1 yb2
sleep 90
docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_all_tablet_servers | tee evidence/final/b6-4-recovered.txt
docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte accounts | tee -a evidence/final/b6-4-recovered.txt
curl -s localhost:8000/reconcile | python3 -m json.tool | tee -a evidence/final/b6-4-recovered.txt
```

Expected: 3 nodes ALIVE, window 1 shows `OK` again, reconcile `ok: true` (no money lost).

Wait until window 1 ends (6 minutes) and prints `SUMMARY`. It shows the write-unavailable windows in seconds. These are the measured results.

---

## B7. Reconciliation + all tests

```bash
curl -s localhost:8000/reconcile | python3 -m json.tool | tee evidence/final/b7-1-reconcile.txt
docker compose exec -T api pytest -v tests/ | tee evidence/final/b7-2-integration-suite.txt
```

Expected: `ok: true` and `10 passed`.

---

## B8. Redeploy: data survives a restart

```bash
balances > evidence/final/b8-1-before.txt
curl -s localhost:8000/reconcile | j '["total_balance"]' | tee -a evidence/final/b8-1-before.txt
docker compose down
docker volume ls | grep -E "yb|minio" | tee evidence/final/b8-2-volumes.txt
docker compose up -d minio yb1 yb2 yb3
sleep 60
docker compose up -d --build api backup-worker-1 backup-worker-2
until curl -sf localhost:8000/health; do sleep 3; done; echo
balances > evidence/final/b8-3-after.txt
curl -s localhost:8000/reconcile | j '["total_balance"]' | tee -a evidence/final/b8-3-after.txt
diff evidence/final/b8-1-before.txt evidence/final/b8-3-after.txt && echo 'DATA SURVIVED REDEPLOY' | tee evidence/final/b8-4-result.txt
curl -s localhost:8000/files/$RFID/download/restored | shasum -a 256 | tee -a evidence/final/b8-4-result.txt
```

Important: `down` **without** `-v`. The volumes stay, so the data stays.

Security (MinIO passwords are not in Git, the bucket is private):

```bash
git check-ignore .env | tee evidence/final/b8-5-security.txt
git ls-files | grep -c '^\.env$' | tee -a evidence/final/b8-5-security.txt
curl -s -o /dev/null -w "anonymous S3 GET -> HTTP %{http_code}\n" "http://localhost:9000/$S3_BUCKET/originals/$RUN_ID/receipts/$T1.json" | tee -a evidence/final/b8-5-security.txt
```

Expected: `.env` is ignored, `0` `.env` files in Git, anonymous GET → 403.

---

## B9. Load test at 3 levels

```bash
./scripts/load_levels.sh
```

Levels: low (50 requests, 5 in parallel), medium (200 / 20), high (500 / 50). Output: `evidence/final/b9-load-levels.txt`. At the end, reconciliation must be `ok: true`.

Machine details for the report (saved in `evidence/final/run_manifest.txt`):

```bash
{ sw_vers; sysctl -n machdep.cpu.brand_string; echo "RAM: $(($(sysctl -n hw.memsize)/1024/1024/1024)) GB"; docker --version; docker compose version; docker info --format 'Docker memory: {{.MemTotal}} bytes, CPUs: {{.NCPU}}'; }
```

---

## Final commit and tag

```bash
git add -A
git commit -m "Final project: evidence, report, slides, README"
git tag -a final -m "Final project submission"
git push origin main --tags
```

---

## Short plan for the live demo

1. `docker compose ps` — all services are running
2. `pay $ALICE $BOB 10.00 live-001` → 201; `curl -s localhost:8000/ledger/<id>` → DEBIT + CREDIT
3. `pay $ALICE $BOB 10.00 live-001` again → 200, the same id
4. `curl -s localhost:8000/transfers/<id>/receipt/verify` → deterministic + backup_verified
5. Worker: `docker compose kill backup-worker-1` → worker-2 finishes the job → `docker compose start backup-worker-1`
6. Database: `docker compose kill yb1` → transfers still work → `docker compose start yb1`
7. `docker compose down && docker compose up -d` → `balances` and `/reconcile` are the same