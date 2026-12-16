# Campus Wallet — Final Project: все команды по порядку (B0–B9)

Как работать с этим файлом:
- Копируйте **один блок** → вставляйте в Terminal → ждите конца.
- Все выводы сами сохраняются в `evidence/final/` (команда `tee`).
- Присылайте мне вывод после **B1**, после **B5** и в конце (zip). Если где-то ошибка — присылайте сразу.
- Всё запускается в папке проекта. Если открыли новое окно Terminal, сначала сделайте блок **B0.3** ещё раз.

---

## B0. Подготовка (один раз)

### B0.1 Поставить изменения в код

Положите `final-changes.patch` в папку проекта. Потом:

```bash
cd ~/путь/к/final_project_gulnaz_distr
git status
git apply --check final-changes.patch && git apply final-changes.patch
git status
```

`git status` должен показать изменённые и новые файлы. Если `git apply --check` пишет ошибку — пришлите мне её. Тогда используйте zip с файлами.

Сохраните изменения в Git:

```bash
git add -A
git commit -m "Final: multi-host DB URL, transfer retry, reconcile, receipt verify, race/probe/load scripts, tests"
rm final-changes.patch
```

### B0.2 Обновить `.env`

Теперь API знает все 3 ноды. Профиль `cluster` включается сам.

```bash
sed -i '' 's#^DATABASE_URL=.*#DATABASE_URL=postgresql://yugabyte:yugabyte@yb1:5433,yb2:5433,yb3:5433/yugabyte#' .env
grep -q '^COMPOSE_PROFILES=' .env || echo 'COMPOSE_PROFILES=cluster' >> .env
grep -E '^(DATABASE_URL|COMPOSE_PROFILES|RUN_ID|S3_BUCKET)=' .env
```

### B0.3 Переменные и помощники (в каждом новом окне Terminal)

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

Что это:
- `j` — достаёт одно поле из JSON.
- `acc имя сумма` — создаёт счёт.
- `pay от кому сумма ключ` — делает перевод и печатает HTTP-код, число попыток и ответ.
- `balances` — все балансы.
- `sql "запрос"` — SQL прямо в YugabyteDB.

### B0.4 Чистый старт

⚠️ Эта команда удаляет **старые Docker-данные** (базу и MinIO из endterm). Доказательства endterm лежат в Git, они не пострадают. Новая колонка `initial_balance` требует новую базу.

```bash
docker compose --profile cluster down -v
docker compose build
```

---

## B1. YugabyteDB: 1 нода → 3 ноды

```bash
docker compose up -d minio
sleep 5
aws s3api create-bucket --bucket "$S3_BUCKET"
docker compose up -d yb1
until docker compose exec yb1 postgres/bin/pg_isready -U yugabyte -h yb1; do sleep 2; done
docker compose exec -T yb1 bin/yugabyted status --base_dir=/home/yugabyte/yb_data | tee evidence/final/b1-1-single-node.txt
```

Ждём: 1 нода, Replication Factor = 1.

Добавляем 2 ноды:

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

Ждём: 3 tablet server ALIVE, 3 master, `numReplicas: 3`. yugabyted сам ставит RF=3, когда приходит третья нода.

Запускаем приложение:

```bash
docker compose up -d api
until curl -sf localhost:8000/health; do sleep 3; done; echo
docker compose up -d backup-worker-1 backup-worker-2
sleep 5
docker compose ps | tee evidence/final/b1-4-compose-ps.txt
```

Лидеры по tablet'ам (таблицы уже созданы):

```bash
for t in accounts transfers ledger_entries; do echo "== $t"; docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte $t; done | tee evidence/final/b1-5-tablet-leaders.txt
```

Скриншоты:
- http://localhost:15433 — yugabyted UI: 3 ноды, RF 3 → `evidence/final/b1-ui-nodes.png`
- http://localhost:17000/tablet-servers — master UI: 3 сервера, у каждого свои лидеры → `evidence/final/b1-master-ui.png`

📩 **Пришлите мне вывод B1.**

---

## B2. Счета и первый перевод (атомарный, double-entry)

```bash
acc alice 500.00 | tee /tmp/alice.json; echo
acc bob 100.00 | tee /tmp/bob.json; echo
export ALICE=$(j '["account_id"]' < /tmp/alice.json)
export BOB=$(j '["account_id"]' < /tmp/bob.json)
balances | tee evidence/final/b2-1-accounts-before.txt
```

Перевод:

```bash
pay $ALICE $BOB 75.50 demo-transfer-001 | tee evidence/final/b2-2-transfer.txt
export T1=$(j '["transfer_id"]' < /tmp/tr.json)
curl -s localhost:8000/ledger/$T1 | python3 -m json.tool | tee evidence/final/b2-3-ledger.txt
balances | tee evidence/final/b2-4-accounts-after.txt
```

Ждём: HTTP 201, 2 записи ledger (DEBIT alice, CREDIT bob), alice 424.50, bob 175.50.

Откат (rollback): перевод без денег не меняет **ничего**:

```bash
sql "SELECT (SELECT count(*) FROM transfers) AS transfers, (SELECT count(*) FROM ledger_entries) AS ledger, (SELECT count(*) FROM files) AS files;" | tee evidence/final/b2-5-rollback.txt
pay $ALICE $BOB 99999.00 demo-too-big | tee -a evidence/final/b2-5-rollback.txt
sql "SELECT (SELECT count(*) FROM transfers) AS transfers, (SELECT count(*) FROM ledger_entries) AS ledger, (SELECT count(*) FROM files) AS files;" | tee -a evidence/final/b2-5-rollback.txt
balances | tee -a evidence/final/b2-5-rollback.txt
```

Ждём: HTTP 409. Числа до и после одинаковые. Балансы не изменились.

---

## B3. Идемпотентность и гонка

Тот же ключ ещё раз:

```bash
pay $ALICE $BOB 75.50 demo-transfer-001 | tee evidence/final/b3-1-same-key.txt
echo "first transfer_id: $T1"
balances | tee -a evidence/final/b3-1-same-key.txt
```

Ждём: HTTP **200** (не 201), тот же `transfer_id`, балансы не изменились.

Гонка за последний баланс + один ключ параллельно:

```bash
docker compose exec -T api python scripts/race_test.py | tee evidence/final/b3-2-race.txt
```

Ждём: `RACE TEST PASSED` (1×201, 19×409, у отправителя 0.00) и `IDEMPOTENCY TEST PASSED` (один transfer_id).

Сверка:

```bash
curl -s localhost:8000/reconcile | python3 -m json.tool | tee evidence/final/b3-3-reconcile.txt
```

Ждём: `"ok": true`, все checks = true.

---

## B4. Чек (receipt) и его бэкап

```bash
sleep 5
curl -s localhost:8000/transfers/$T1 | python3 -m json.tool | tee evidence/final/b4-1-transfer-with-receipt.txt
export RFID=$(curl -s localhost:8000/transfers/$T1 | j '["receipt"]["file_id"]')
curl -s localhost:8000/files/$RFID | python3 -m json.tool | tee -a evidence/final/b4-1-transfer-with-receipt.txt
curl -s localhost:8000/transfers/$T1/receipt/verify | python3 -m json.tool | tee evidence/final/b4-2-verify.txt
```

Ждём: статус `RECEIPT_READY`, чек `BACKED_UP`, job `VERIFIED`, `deterministic: true`, `backup_verified: true`. Все hash одинаковые.

Сам чек и объекты в MinIO:

```bash
curl -s localhost:8000/files/$RFID/download/original -o evidence/final/receipt-original.json
cat evidence/final/receipt-original.json
aws s3 ls s3://$S3_BUCKET/ --recursive | grep -E "$T1|$RFID" | tee evidence/final/b4-3-s3-objects.txt
```

Потеря оригинала чека → восстановление:

```bash
docker compose exec -T api python scripts/simulate_loss.py "originals/$RUN_ID/receipts/$T1.json" | tee evidence/final/b4-4-receipt-restore.txt
aws s3api head-object --bucket "$S3_BUCKET" --key "originals/$RUN_ID/receipts/$T1.json" 2>&1 | tee -a evidence/final/b4-4-receipt-restore.txt
curl -s -X POST localhost:8000/files/$RFID/restore -H "X-Admin-Token: $ADMIN_TOKEN" | python3 -m json.tool | tee -a evidence/final/b4-4-receipt-restore.txt
curl -s localhost:8000/files/$RFID/download/restored -o evidence/final/receipt-restored.json
shasum -a 256 evidence/final/receipt-original.json evidence/final/receipt-restored.json | tee -a evidence/final/b4-4-receipt-restore.txt
cmp evidence/final/receipt-original.json evidence/final/receipt-restored.json && echo 'RECEIPT RESTORE PASSED' | tee -a evidence/final/b4-4-receipt-restore.txt
curl -s localhost:8000/transfers/$T1/receipt/verify | python3 -m json.tool | tee -a evidence/final/b4-4-receipt-restore.txt
```

Ждём: head-object → 404, restore → RESTORED, два hash одинаковые, `RECEIPT RESTORE PASSED`, в verify `original_sha256: null`, а `restored_sha256` = catalogue.

Скриншот: MinIO console http://localhost:9001 → bucket → `originals/.../receipts/` и `backups/` → `evidence/final/b4-minio.png`

---

## B5. Worker завис посреди задачи → другой worker забирает (lease)

Сначала все старые задачи должны быть закончены:

```bash
curl -s localhost:8000/reconcile | j '["receipt_status"]'
```

Там должны быть только `BACKED_UP` и `RESTORED`. Если есть `PENDING` или `UPLOADED` — подождите 10 секунд и проверьте снова.

Делаем worker медленным (20 с на задачу, lease = 15 с):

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

Ждём: `job claimed ... attempts=1 worker=worker-1`.

Замораживаем worker-1 посреди работы и запускаем worker-2:

```bash
echo "$(date +%H:%M:%S) pause worker-1" | tee evidence/final/b5-timeline.txt
docker compose pause backup-worker-1
curl -s localhost:8000/files/$LFID | python3 -m json.tool | tee evidence/final/b5-2-running.txt
echo "$(date +%H:%M:%S) start worker-2" | tee -a evidence/final/b5-timeline.txt
docker compose start backup-worker-2
sleep 45
curl -s localhost:8000/files/$LFID | python3 -m json.tool | tee evidence/final/b5-3-reclaimed.txt
```

Ждём: сначала `RUNNING, worker-1, attempts 1`. Потом `VERIFIED, worker-2, attempts 2`.

Размораживаем worker-1. Он пробует закончить старую работу, но получает отказ:

```bash
echo "$(date +%H:%M:%S) unpause worker-1" | tee -a evidence/final/b5-timeline.txt
docker compose unpause backup-worker-1
sleep 25
docker compose logs backup-worker-1 | grep -E "claimed|verified|ignored" | tail -5 | tee evidence/final/b5-4-logs.txt
docker compose logs backup-worker-2 | grep -E "claimed|verified" | grep -E "$LFID" | tee -a evidence/final/b5-4-logs.txt
```

Ждём в логах worker-1: `completion ignored because another worker owns job=...`. Это защита от двойного завершения.

(Вариант с настоящим падением, тоже можно показать на защите: вместо `pause` сделать `docker compose kill backup-worker-1`, а потом `docker compose start backup-worker-1`.)

Возвращаем нормальную скорость:

```bash
export WORKER_DELAY_SECONDS=0
docker compose up -d backup-worker-1 backup-worker-2
```

📩 **Пришлите мне вывод B2–B5.**

---

## B6. Отказ нод YugabyteDB (Raft)

Нужно **2 окна Terminal**. В обоих сначала `cd` в папку проекта и блок **B0.3**.

**Окно 1** — probe: перевод каждые 0,5 с, 6 минут:

```bash
docker compose exec -T api python scripts/probe_writes.py 360 | tee evidence/final/b6-probe.txt
```

**Окно 2** — делаем отказы. Запускайте блоки по очереди и смотрите на окно 1.

Лидеры до отказа:

```bash
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_all_masters | tee evidence/final/b6-1-before.txt
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte accounts | tee -a evidence/final/b6-1-before.txt
sleep 20
```

**Отказ 1 ноды** (жёсткое падение yb1):

```bash
echo "$(date +%H:%M:%S) kill yb1" | tee evidence/final/b6-timeline.txt
docker compose kill yb1
sleep 40
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_all_tablet_servers | tee evidence/final/b6-2-one-node-down.txt
docker compose exec -T yb2 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte accounts | tee -a evidence/final/b6-2-one-node-down.txt
curl -s localhost:8000/reconcile | j '["ok"]' | tee -a evidence/final/b6-2-one-node-down.txt
```

Ждём: yb1 DEAD, лидеры переехали на yb2/yb3, в окне 1 почти все `OK`, reconcile `True`.

**Отказ 2 нод** (большинства больше нет):

```bash
echo "$(date +%H:%M:%S) kill yb2" | tee -a evidence/final/b6-timeline.txt
docker compose kill yb2
sleep 40
curl -s -m 15 -o /dev/null -w "health HTTP %{http_code}\n" localhost:8000/health | tee evidence/final/b6-3-two-nodes-down.txt
```

Ждём: в окне 1 идут `FAIL` (503 или ReadTimeout). Одна нода из трёх — не большинство, Raft не может выбрать лидера.

**Восстановление:**

```bash
echo "$(date +%H:%M:%S) start yb1 yb2" | tee -a evidence/final/b6-timeline.txt
docker compose start yb1 yb2
sleep 90
docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_all_tablet_servers | tee evidence/final/b6-4-recovered.txt
docker compose exec -T yb1 bin/yb-admin -master_addresses $M list_tablets ysql.yugabyte accounts | tee -a evidence/final/b6-4-recovered.txt
curl -s localhost:8000/reconcile | python3 -m json.tool | tee -a evidence/final/b6-4-recovered.txt
```

Ждём: 3 ноды ALIVE, в окне 1 снова `OK`, reconcile `ok: true` (деньги не потерялись).

Дождитесь, пока окно 1 закончит (6 минут) и напечатает `SUMMARY`. Там будут окна недоступности записи в секундах — это ваши **измеренные результаты**.

---

## B7. Сверка + все тесты

```bash
curl -s localhost:8000/reconcile | python3 -m json.tool | tee evidence/final/b7-1-reconcile.txt
docker compose exec -T api pytest -v tests/ | tee evidence/final/b7-2-integration-suite.txt
```

Ждём: `ok: true` и `10 passed`.

---

## B8. Redeploy: данные переживают перезапуск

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

Важно: `down` **без** `-v`. Volumes остаются → данные живы.

Безопасность (пароли MinIO не в Git, bucket закрыт):

```bash
git check-ignore .env | tee evidence/final/b8-5-security.txt
git ls-files | grep -c '^\.env$' | tee -a evidence/final/b8-5-security.txt
curl -s -o /dev/null -w "anonymous S3 GET -> HTTP %{http_code}\n" "http://localhost:9000/$S3_BUCKET/originals/$RUN_ID/receipts/$T1.json" | tee -a evidence/final/b8-5-security.txt
```

Ждём: `.env` в ignore, `0` файлов `.env` в Git, анонимный GET → 403.

---

## B9. Нагрузка на 3 уровнях

```bash
./scripts/load_levels.sh
```

Уровни: low (50 запросов, 5 параллельно), medium (200 / 20), high (500 / 50). Результат: `evidence/final/b9-load-levels.txt`. В конце сверка должна быть `ok: true`.

Данные о машине для отчёта:

```bash
{ sw_vers; sysctl -n machdep.cpu.brand_string; echo "RAM: $(($(sysctl -n hw.memsize)/1024/1024/1024)) GB"; docker --version; docker compose version; docker info --format 'Docker memory: {{.MemTotal}} bytes, CPUs: {{.NCPU}}'; } | tee evidence/final/b9-machine.txt
```

---

## Отправка мне

```bash
zip -r evidence-final.zip evidence/final
```

📩 Пришлите `evidence-final.zip`. По нему я напишу отчёт, слайды, README, WORKLOG и run manifest.

## Финал (когда отчёт и слайды готовы)

```bash
git add -A
git commit -m "Final project: evidence, report, slides, README"
git tag -a final -m "Final project submission"
git push origin main --tags
```

---

## Короткая шпаргалка для live-демо на защите

1. `docker compose ps` — все сервисы работают
2. `pay $ALICE $BOB 10.00 live-001` → 201; `curl -s localhost:8000/ledger/<id>` → DEBIT + CREDIT
3. `pay $ALICE $BOB 10.00 live-001` ещё раз → 200, тот же id
4. `curl -s localhost:8000/transfers/<id>/receipt/verify` → deterministic + backup_verified
5. Worker: `docker compose kill backup-worker-1` → задачу заканчивает worker-2 → `docker compose start backup-worker-1`
6. БД: `docker compose kill yb1` → перевод всё ещё работает → `docker compose start yb1`
7. `docker compose down && docker compose up -d` → `balances` и `/reconcile` такие же
