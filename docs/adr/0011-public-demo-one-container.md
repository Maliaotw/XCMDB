# ADR 0011：公開 demo 是一個容器、免費方案、錄好的模擬器

- 狀態：採用（第六期）
- 日期：2026-12-23

## 背景

公開 demo 要讓面試官隨時點得開，但整個專案不花錢（不綁卡、不付費）。本機 stack 有 17 個容器（vcsim、moto、Redfish、5 台 SSH 假主機、reaper、agent 模擬…），沒有一個免費主機放得下。

2026-12 查到的免費方案（不綁卡）：

| 方案 | 能跑什麼 | 限制 | 結論 |
| --- | --- | --- | --- |
| Render 免費 web service | Docker 容器 | 512 MB、0.1 CPU；閒置 15 分鐘休眠、喚醒約 1 分鐘；每月 750 小時；沒有免費 worker 和 cron | **採用** |
| Render 免費 Postgres | Postgres | 1 GB，建立 30 天後刪除 | 不採用（每月要重建） |
| Neon 免費 | Postgres | 每專案 1 GB、每月 100 CU-小時，閒置 5 分鐘暫停 | **採用** |
| Render 免費 Key Value | Redis 相容 | 不持久 | **採用**（只當佇列，狀態在資料庫） |
| Oracle Cloud、Koyeb、Fly.io、Cloud Run | 容器或 VM | 註冊要綁卡（Koyeb 2026-02 起沒有免費方案） | 排除 |
| Hugging Face Spaces | Docker | 2026-07 起免費帳號的 Docker Space 要 PRO | 排除 |

## 決定

- **一個容器**（`deploy/demo/Dockerfile`）：gunicorn（1 worker、4 threads）同時送 API 和 SPA（WhiteNoise），旁邊一個 Celery worker（`--pool solo --beat`）。同一個網域，refresh cookie 的 `SameSite=Strict` 不用改，也不需要 CORS。規劃原本寫「前端放 CDN」，改成同容器：前端放 CDN 就是兩個網域，refresh cookie 要改成 `SameSite=None` 而且會被瀏覽器的第三方 cookie 限制擋掉。
- **錄好的模擬器**（`DEMO_LITE`）：`record_demo_snapshots` 用真的 Collector 讀本機的 vcsim、Redfish mockup、moto、阿里雲模擬器，存成 `apps/demo/snapshots/*.json`（`sim_seed` 之後一份、`sim_drift` 之後一份）。公開版的 `ReplayCollector` 第一次回傳前者、之後回傳後者；對帳、自動歸屬、變更紀錄、任務中心全部是真的程式。
- **其他模擬**：配置下發用 `DemoSimExecutor`（`SimExecutor` 的模擬主機，內容存在資料庫的 `DemoState`，容器重啟不會清空），VM 佈建一律模擬，agent 由 worker 每 5 分鐘替 38 台主機送簽章回報（走真的 `/api/v1/agent/report`，金鑰從 `AGENT_MASTER_KEY` 推導，不存）。
- **重置**：worker 每次啟動時，資料超過 20 小時就重建（種子資料、每個來源先採集一次、nginx v1 推到支付 API / staging），另外每天 04:00 排程一次。免費主機休眠後喚醒等於重啟，所以「每天重置」不靠一直醒著。
- **reaper**：本機是獨立程序；公開版併進 worker（每 30 秒），並在啟動時先回收一次。worker 死掉時整個容器會跟著結束、被 Render 重啟，啟動時的回收會接手。
- **金鑰**：`DJANGO_SECRET_KEY`、`AGENT_MASTER_KEY` 由 Render 產生，只存在平台的環境變數；資料庫連線字串在 Render 介面貼上，不進 repo。示範密碼 `xcmdb-demo` 刻意公開（試用按鈕）。

- **任何人都能改的資料，要擋住會讓下一個訪客壞掉的那幾種**（第六期對抗審查）：
  - 每 15 分鐘和每次啟動檢查：示範帳號的角色綁定還在、模擬 agent 至少一半沒被撤銷、資料庫小於 400 MB（`DEMO_MAX_DB_MB`），不符合就立刻重置。
  - 重置時 `TRUNCATE` 稽核和登入紀錄（資料列是 append-only，只能整張清）；稽核的欄位值超過 2000 字只留前段；公開版請求內容上限 128 KB。
  - 每人速率限制改成「帳號 + 來源位址」一起算（大家共用 3 個帳號）；登入每個位址每分鐘 30 次。
  - 重置時訪客剛好按了「立即採集」：訪客那次就當基準，模擬 agent 清單在種子資料後馬上存，任何一步失敗都不會讓後面的步驟跳過。
  - 免費 Redis 重啟就忘了排隊的訊息：等超過 2 分鐘的採集任務、配置下發、VM 佈建會重送一次（每個 runner 都在鎖裡認領，重送不會重做）。

## 後果

- 0.1 CPU 是瓶頸：同樣條件（`docker run --cpus 0.1 --memory 512m`）實測重啟約 25 秒可以回應、記憶體約 240–300 MB；Django 預設的 PBKDF2 讓登入要 4–5 秒，所以公開版用 2 萬輪的 `DemoPBKDF2PasswordHasher`（密碼本來就印在登入頁）。
- 第一次打開要等主機喚醒（Render 顯示自己的等待頁），之後一般 API 約 0.1–0.2 秒。
- 公開版的 `/admin` 關閉（demo 沒有 staff 帳號）。
- 任何人都能用 demo 帳號改資料（這是 demo 的目的），隔天重置；速率限制照舊。
