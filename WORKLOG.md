# Work log and contribution record

Individual project. Student: Zhaiylgan Gulnaz. All work below was done by me. AI assistance (Claude) is described at the end.

| Date | Time (UTC+5) | What I did | Result / evidence |
|---|---|---|---|
| 2026-12-07 | 16:53 | Added project config, Dockerfile, Docker Compose, schema, MinIO helpers, file API, backup worker, loss script, integration test | commits on 2026-12-07 |
| 2026-12-07 | 17:07–17:10 | Fixed local problems: yb1 port 5433 → 15434, YugabyteDB containers as root | stack started |
| 2026-12-07 | 17:11–17:17 | Endterm run: upload, backup, loss, restore | `evidence/run_manifest.txt`, test 1 passed |
| 2026-12-07 | 17:46–18:22 | Endterm report, slides, README, screenshots | `report/`, `slides/`, `evidence/` |
| 2026-12-08 | — | Endterm pre-defense, tag `endterm` | tag `endterm` |
| 2026-12-16 | 17:10–18:00 | Read final requirements (B1–B9), planned missing parts | plan in DEMO.md |
| 2026-12-16 | 18:00–20:30 | Applied final code changes: multi-host DB URL, retry, reconcile and receipt-verify endpoints, scripts, tests | commit "Final: multi-host DB URL, …" |
| 2026-12-16 | 20:32–20:36 | B1: grew YugabyteDB from 1 node (RF 1) to 3 nodes (RF 3) | `evidence/final/b1-*` |
| 2026-12-16 | 20:37–20:38 | B2: accounts, first transfer, rollback test | `evidence/final/b2-*` |
| 2026-12-16 | 20:38–20:40 | B3: same key, race test, reconciliation | `evidence/final/b3-*` |
| 2026-12-16 | 20:40–20:41 | B4: receipt verify, loss, restore | `evidence/final/b4-*` |
| 2026-12-16 | 20:41–20:44 | B5: worker-1 frozen, worker-2 took the job after lease expiry | `evidence/final/b5-*` |
| 2026-12-16 | 20:45–20:51 | B6: kill 1 node, kill 2 nodes, recovery, probe measurements | `evidence/final/b6-*` |
| 2026-12-16 | 20:52–20:54 | B7: reconciliation, full integration suite (10 passed) | `evidence/final/b7-*` |
| 2026-12-16 | 20:54–20:55 | B8: down / up, data survived, security checks | `evidence/final/b8-*` |
| 2026-12-16 | 20:55–20:56 | B9: load tests at 3 levels | `evidence/final/b9-load-levels.txt` |
| 2026-12-16 | 21:00–21:30 | Screenshots, final report, slides, README, run manifest | `report/`, `slides/`, tag `final` |

## AI assistance

I used Claude (Anthropic) to explain the requirements, write the final code changes and scripts, and draft the report, slides and this README. I ran every command, checked every output and took every screenshot myself. I am responsible for correctness and can explain every file.
