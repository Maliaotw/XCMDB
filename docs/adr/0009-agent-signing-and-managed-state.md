# ADR 0009：Agent 回報的簽章與納管狀態

- 狀態：採用（第五期）
- 日期：2026-12-23

## 背景

舊版 agent 用 `MD5(共用金鑰|時間)` 認證，過期和重放檢查只設了錯誤訊息、沒擋請求，重放清單放在單一程序的記憶體，伺服器用 `ast.literal_eval` 解析內容。新版要擋重放、擋過期時間戳、多個 gunicorn worker 都成立，而且資料庫外洩不能讓人偽造回報。

## 決定

- **每台主機一把金鑰**，在主機頁「註冊 Agent」產生，secret 只回傳一次。資料庫只存 `key_id` 和亂數 `salt`；secret = `HMAC(AGENT_MASTER_KEY, "xcmdb-agent:<key_id>:<salt>")`，不存。沒有 master key 的資料庫備份不能偽造回報；換金鑰＝換 salt。
- **簽章**：`HMAC-SHA256(secret, METHOD \n PATH \n TIMESTAMP \n NONCE \n sha256(body))`，放在 `X-XCMDB-Agent / -Timestamp / -Nonce / -Signature`。後端和 agent 各有一份實作，測試用同一組向量確認一致。
- **順序**：先檢查標頭格式和時間戳（±300 秒，ASCII 數字）→ 讀 body（上限 256 KB）→ 驗簽章 → 才寫 nonce。沒有金鑰的人不能把真 agent 的 nonce 用掉。
- **nonce 存 PostgreSQL**（`unique(agent, nonce)`），不用規劃裡寫的 Redis：唯一約束本身就是重放檢查，所有 worker 共用，不多一個依賴；保留 2 × 300 + 60 秒後清掉。40 台、每分鐘一筆的量 PostgreSQL 綽綽有餘。
- **納管狀態存在 `Resource.managed_state`**，清單、儀表板、拓樸直接查：
  - 回報時設「已納管」；Celery beat 每 30 秒用一個條件式 UPDATE 把超過門檻的設成「失聯」，把沒有有效 agent 的設回「未納管」（撤銷和回報同時發生時的保險）。
  - 門檻 = max(AGENT_LOST_SECONDS=300, 2 × agent 的間隔)，上限 AGENT_LOST_MAX_SECONDS=900：每 5 分鐘回報一次的公開 demo 不會在兩次回報之間閃成失聯，agent 也不能自稱間隔一小時來裝活兩小時。
  - 註冊了但沒回報過算「未納管」（還沒裝起來）。
- **回報時鎖 agent 列再檢查一次金鑰**：簽章驗完到寫入之間如果被撤銷或換了金鑰，以撤銷為準（拒收），不會把主機留在已納管。
- **不收命令列參數**：進程只收 pid、名稱、使用者、CPU、記憶體、RSS。命令列常帶密碼和 token。
- **權限**：`agent.view`（看負載、進程、監聽埠）和 `agent.manage`（註冊、撤銷），都受業務線範圍限制，而且 agent 清單再和 `resource.view` 取交集（agent 資料裡有主機名稱、IP、業務線）。
- **負載只留 7 天**（LoadSample，每小時清一次）；曲線 API 依時間分桶取平均，最多約 360 點。長期趨勢和告警是 Prometheus／Zabbix 的工作。

## 後果

- 改 `AGENT_MASTER_KEY`（或沒設時的 `DJANGO_SECRET_KEY`）會讓所有 agent 失效，要重新註冊。公開環境一定要另外設，不能用預設值。
- 回報經過的代理不能改路徑（簽章包含 PATH）；裝在子路徑底下要讓代理保留前綴。
- 示範環境：5 台假主機各自只掛自己的金鑰目錄，33 台模擬主機的金鑰只有 agent-sim 看得到，檔案 0600。
