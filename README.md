# Campus Wallet — File Backup and Recovery (Endterm)

Distributed and Cloud Computing, endterm pre-defense.
Student: Zhaiylgan Gulnaz. Run ID: `CWFB-GULNAZ-RUN01`.

The service accepts a file through an API, stores the original in MinIO, keeps a file catalogue with a SHA-256 checksum, makes a verified backup with a background worker, and restores the file byte-identical after the original is lost.

## Architecture

| Service | Role |
|---|---|
| `api` | FastAPI. Upload, catalogue, download, restore. |
| `yb1` | YugabyteDB (PostgreSQL API). Tables `files` and `backup_jobs`. |
| `minio` | Local S3-compatible object storage. |
| `backup-worker-1` | Claims backup jobs, copies objects, verifies checksums. |

S3 key layout in bucket `campus-wallet-gulnaz`:

```
originals/<RUN_ID>/<file_id>/<file name>
backups/<RUN_ID>/<file_id>/<file name>
restored/<RUN_ID>/<file_id>/<file name>
```

## Workflow

1. `POST /files` reads the file, computes SHA-256, stores it under `originals/`, writes a catalogue row (`UPLOADED`) and a backup job (`PENDING`).
2. The worker claims the job (`RUNNING`, with a lease), checks the original hash, copies it to `backups/`, downloads the backup, checks the hash again, then sets the job to `VERIFIED` and the file to `BACKED_UP`.
3. If the original is lost, `POST /files/{id}/restore` copies the verified backup to `restored/`, checks the hash against the catalogue, and sets the file to `RESTORED`.

## Requirements

- Docker Desktop with Docker Compose
- AWS CLI v2 (used only as an S3 client for local MinIO)
- macOS, Linux, or Windows with WSL

## Setup

```bash
cp .env.example .env
```

Edit `.env`: set `RUN_ID`, `ADMIN_TOKEN` (for example `openssl rand -hex 24`), `S3_BUCKET`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`. Do not commit `.env`.

```bash
set -a; source .env; set +a
export AWS_ENDPOINT_URL=http://localhost:9000
export AWS_DEFAULT_REGION=us-east-1
```

## Start

```bash
docker compose up -d minio
aws s3api create-bucket --bucket "$S3_BUCKET"
docker compose up -d yb1
until docker compose exec yb1 postgres/bin/pg_isready -U yugabyte -h yb1; do sleep 2; done
docker compose up --build -d api backup-worker-1
docker compose ps
curl http://localhost:8000/health
```

MinIO console: http://localhost:9001

## Demo: upload, backup, loss, restore

```bash
printf 'Campus recovery evidence for %s\n' "$RUN_ID" > sample.txt
curl -X POST "http://localhost:8000/files?owner_name=gulnaz" -H "X-Admin-Token: $ADMIN_TOKEN" -F "file=@sample.txt"
export FILE_ID='<file_id from the response>'
curl -s "http://localhost:8000/files/$FILE_ID" | python3 -m json.tool
shasum -a 256 sample.txt

export ORIGINAL_KEY=$(aws s3api list-objects-v2 --bucket "$S3_BUCKET" --prefix "originals/$RUN_ID/$FILE_ID/" --query 'Contents[0].Key' --output text)
docker compose exec api python scripts/simulate_loss.py "$ORIGINAL_KEY"
aws s3api head-object --bucket "$S3_BUCKET" --key "$ORIGINAL_KEY" || true

curl -X POST "http://localhost:8000/files/$FILE_ID/restore" -H "X-Admin-Token: $ADMIN_TOKEN"
curl -L "http://localhost:8000/files/$FILE_ID/download/restored" -o restored-copy.txt
shasum -a 256 sample.txt restored-copy.txt
cmp sample.txt restored-copy.txt && echo 'RESTORE TEST PASSED'
```

On macOS use `shasum -a 256` instead of `sha256sum`.

## Test

```bash
docker compose exec api pytest -q tests/test_integration.py::test_upload_backup_loss_and_restore
```

Result on my machine: `1 passed in 1.46s`. Raw output: `evidence/integration-test.txt`.

## API routes used in the endterm

| Method | Route | Auth |
|---|---|---|
| GET | `/health` | no |
| POST | `/files?owner_name=...` | `X-Admin-Token` |
| GET | `/files`, `/files/{file_id}` | no |
| GET | `/files/{file_id}/download/{original\|backup\|restored}` | no |
| POST | `/files/{file_id}/restore` | `X-Admin-Token` |

Invalid requests: no token → 401, empty file → 422, file over 5 MiB → 413, restore without verified backup → 409.

## My changes to the reference code

- `yb1` host port changed from `5433` to `15434`, because port 5433 was already used on my Mac. Inside Docker the database still listens on 5433.
- `user: root` added to the YugabyteDB services. The new image runs as user `yugabyte`, and it could not write to the Docker volume (`PermissionError`).
- `import hashlib` moved to the top of `app/main.py`.
- `.DS_Store` added to `.gitignore`.

## Security

- `.env` is in `.gitignore`. Only `.env.example` with placeholder values is in Git.
- MinIO objects are private. Every request must be signed with the MinIO credentials.
- Upload and restore need the `X-Admin-Token` header.

## Limitations

- One database node and one worker. No high availability in the endterm.
- Original and backup are in the same bucket on the same machine. If the disk or the laptop is lost, both are lost.
- The whole file is read into memory. Maximum file size is 5 MiB.
- The database and S3 are not one atomic transaction.
- The YugabyteDB container runs as root.

## AI use

I used Claude (Anthropic) to explain the lab, fix the Docker errors, and draft this README and the report. I ran every command myself and I can explain every file.
