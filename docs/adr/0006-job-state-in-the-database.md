# 0006：任務狀態存在資料庫，Celery 只送「跑 job 42」

- 狀態：採用（第二期）
- 日期：2026-12-23

## 背景

採集要能手動觸發、排程、重試、取消，而且 worker 被殺掉時任務不能永遠卡在「執行中」。只靠 Celery 的 task state 做不到：取消要 revoke、重試狀態在 broker 裡、worker 死掉的訊息要等 visibility timeout（Redis 預設 1 小時）才會重送。

## 決定

- `Job` 表是唯一的事實來源：狀態、次數、進度、日誌、錯誤原因、心跳。Celery 訊息只帶 job id。
- `run_job` 先在交易裡鎖住 job 列（只鎖 job，不鎖關聯的來源）**認領**：不是「排隊中」就什麼都不做，所以重複或遲到的訊息無害。
- 同一個來源同時最多一個進行中的任務：資料庫部分唯一約束（`status in (pending, running)`），連按兩次或撞到排程都不會跑兩份。
- 重試：失敗回到「排隊中」並記下原因，延遲後重送，最多 3 次。**設定錯誤**（Region 不存在、帳號對不上、兩個來源指向同一個雲帳號）第一次就失敗並說明，不浪費三次。
- 取消：排隊中直接取消；執行中標記，下一個步驟（含對帳開始前）停止，什麼都不寫。
- 心跳：執行時另開一條執行緒（自己的資料庫連線）定期更新心跳，長時間的採集或對帳交易都不會被誤判成 worker 死了。
- **Reaper 是獨立的程序**（`manage.py reap_jobs`，compose 的 `reaper` 服務），不是 Celery task：task 會跑在它要看守的那個 worker 上，唯一的 worker 死了就沒人發現。心跳超過 `COLLECT_STALE_SECONDS` 的任務重新排隊，次數用完就標失敗。
- 防止舊的嘗試寫入：對帳開始時再鎖一次 job 列，確認狀態仍是「執行中」且次數沒變（fencing），否則放棄；結束時的狀態更新也帶同樣條件。
- 日誌只寫筆數和錯誤，不寫資源名稱：任務是依來源的業務線過濾，資源層級的細節在變更紀錄裡，照資源的業務線過濾。

## 為什麼

- 任何能改一列資料的東西（API、reaper、排程）都能重試、取消、重排，不需要碰 broker。
- 狀態可以查、可以測（`tests/test_jobs.py`、`tests/test_review_phase2_races.py` 用真的執行緒和交易重現 reaper 和第二個 worker 搶同一個任務）。
- `scripts/verify.sh` 會在真的環境殺掉 worker，看任務被重新排隊、在重啟的 worker 上完成。

## 代價

- 多一個常駐的小程序（reaper）。
- 心跳間隔是 `COLLECT_STALE_SECONDS / 4`；判定中斷最慢要 `COLLECT_STALE_SECONDS + COLLECT_REAP_INTERVAL`（預設 120 + 30 秒）。
- 進度改用輪詢（任務頁只在有進行中的任務時每 1.5 秒問一次），沒有做 SSE：gunicorn 同步 worker 一條 SSE 連線就佔住一個 worker。
