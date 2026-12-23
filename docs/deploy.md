# 部署公開 demo（Render + Neon，免費、不綁卡）

公開 demo 是一個 Docker 容器（`deploy/demo/Dockerfile`），跑在 Render 的免費 web service；資料庫是 Neon 的免費 Postgres。為什麼這樣選、各家的限制見 [ADR 0011](adr/0011-public-demo-one-container.md)。

```
瀏覽器 ──► Render 免費 web service（一個容器，0.1 CPU / 512 MB）
            ├─ gunicorn：/api（Django + DRF）和 SPA（WhiteNoise）
            └─ Celery worker + beat：採集重播、VM 佈建、配置下發、模擬 agent、reaper、每日重置
                 │                         │
                 ▼                         ▼
          Neon Postgres（免費）     Render Key Value（免費，只當佇列）
```

## 要做的事（帳號都要你自己註冊）

1. **Neon**：到 neon.com 用 GitHub 註冊 → 建一個 project（名稱 `xcmdb-demo`，Postgres 17，區域選 **AWS Asia Pacific (Singapore)**）→ 在 Connect 視窗**關掉 Connection pooling**，複製連線字串（`postgresql://…neon.tech/neondb?sslmode=require…`）。不要貼到任何聊天或 issue 裡。
2. **Render**：到 render.com 用 GitHub 註冊（Hobby 方案，不用填卡）→ New → **Blueprint** → 選 `Maliaotw/XCMDB`、分支 `v2` → Render 讀到 `render.yaml`，列出 `xcmdb-demo`（web）和 `xcmdb-demo-redis`（Key Value）→ 它會要你填 `DATABASE_URL`，貼上第 1 步的連線字串 → Apply。
3. 等第一次部署完成（建置約 5–10 分鐘），網址是 `https://xcmdb-demo-xxxx.onrender.com`。第一次啟動會建表和種子資料，約 1–2 分鐘後登入頁的試用按鈕就能用。

`DJANGO_SECRET_KEY`、`AGENT_MASTER_KEY` 由 Render 自動產生，只存在 Render 的環境變數裡。

## 設定值

| 環境變數 | 來源 | 說明 |
| --- | --- | --- |
| `DATABASE_URL` | 你貼 Neon 的 | 直連字串（不要 pooler：Celery 和 Django 的連線不多，pooler 的交易模式反而要關掉 server-side cursor） |
| `CELERY_BROKER_URL` | Blueprint 自動接 | Render Key Value 的內部位址 |
| `DJANGO_SECRET_KEY`、`AGENT_MASTER_KEY` | Render 產生 | 不要改成好記的值 |
| `DEMO_PASSWORD` | `render.yaml` | `xcmdb-demo`，試用按鈕用的，刻意公開；改了要同時改映像的 `VITE_DEMO_PASSWORD` |
| `NUM_PROXIES` | `render.yaml` | `1`：登入速率限制依訪客 IP 計算 |
| `DEMO_AGENT_INTERVAL` | `render.yaml` | `300`：模擬 agent 每 5 分鐘回報 |
| `DEMO_RESET_HOURS` | 預設 20 | 資料超過幾小時就在下次啟動時重置；每天 04:00 也會重置 |
| `RENDER_EXTERNAL_HOSTNAME` | Render 自動 | 自動加進 `ALLOWED_HOSTS` 和 `CSRF_TRUSTED_ORIGINS` |

## 免費方案的代價

- **休眠**：15 分鐘沒有人用，Render 就讓容器休眠；下一個訪客要等喚醒（Render 會顯示等待頁）加上容器啟動（0.1 CPU 實測約 25 秒）。面試前可以先自己打開一次。
- **慢**：0.1 CPU。一般 API 0.1–0.2 秒，第一次載入和第一次登入會慢一點。
- **額度**：Render 每月 750 小時（只算醒著的時間）、頻寬 5 GB；Neon 每月 100 CU-小時，閒置 5 分鐘就暫停。容器醒著時 worker 每 30 秒碰一次資料庫，所以資料庫跟著容器一起醒、一起睡。
- **資料**：每天重置；任何人都能用 demo 帳號改資料。

## 在本機確認同一個映像

```bash
just verify-demo      # = scripts/verify_demo.sh all
```

用 `--cpus 0.1 --memory 512m` 跑這個映像（同 Render 免費版），量第一次啟動和重啟的時間、跑一遍展示流程（`frontend/e2e-demo/story.spec.ts`）、記下記憶體，證據在 `verify-evidence/<run>/`。CI 的 `demo` job 每次推送都跑一次。

對公開網址跑同一個展示流程：

```bash
E2E_BASE_URL=https://xcmdb-demo-xxxx.onrender.com scripts/verify_demo.sh story
```

## 更新模擬器快照

公開版重播的是 `backend/apps/demo/snapshots/*.json`。模擬器或 Collector 改了之後，在本機 stack 重錄：

```bash
docker compose up -d --build
docker compose exec backend python manage.py sim_seed
docker compose exec backend python manage.py record_demo_snapshots --phase before
docker compose exec backend python manage.py sim_drift
docker compose exec backend python manage.py record_demo_snapshots --phase after
docker compose cp backend:/app/apps/demo/snapshots/. backend/apps/demo/snapshots/
```
