# ADR 0007：通用審批 + 狀態機佈建，稽核 append-only

- 狀態：採用（第三期）

## 決定

1. **審批是通用的一張表**（`approvals.ApprovalRequest`），只知道「誰送、在哪個業務線、誰決定」。各功能註冊一個 handler（`approvals/services.py` 的 `HANDLERS`），在決定的同一個交易裡被呼叫。VM 申請現在用，第四期正式環境的配置下發也用。
2. **決定一次**：`decide()` 是 `UPDATE … WHERE status='pending'`，第二個人更新到 0 列就回 409；不能審批自己的單由資料庫 check constraint 保證。
3. **VM 申請是狀態機**：`provision.models.TRANSITIONS` 一張表；每個按鈕都是從預期狀態出發的條件式 UPDATE。佈建狀態在資料列（`running`、只增不減的 `attempts`、心跳），Celery 訊息只說「佈建第 7 張」，和採集任務（ADR 0006）同一個模式；reaper 也一起看。
4. **佈建方式依叢集決定**：叢集是 vCenter 採集來源採到的，就用那個來源的位址和憑證在 vCenter 建（本機 vcsim）；否則模擬。建出的 VM 直接寫成「那個來源採到的」，下一次採集會沿用同一筆。
5. **稽核 append-only**：資料庫 trigger 拒絕 UPDATE 和 DELETE；所以操作者、業務線都存快照（路徑和名稱），沒有真的外鍵。範圍依「操作當時的業務線」，搬出某業務線的修改也讓原業務線看得到。

## 為什麼

- 審批和建機分開，第四期不用重寫審批。
- 條件式 UPDATE 比應用層鎖簡單，也不怕多個 gunicorn worker。
- 稽核要能拿來對質，就不能讓應用程式（或拿到資料庫帳號的人）改它。

## 代價

- 稽核表不能用 ORM 刪；測試資料庫用 TRUNCATE 清。
- 佈建的心跳要獨立執行緒（慢的 CreateVM 不呼叫進度）。
