# 驗收紀錄：第二期（採集與跨雲）

- 日期：2026-12-23
- 分支：v2
- 目標：同一套採集介面接 vCenter、iDRAC、AWS、阿里雲（全部用模擬器），對帳寫出變更紀錄，新資源依標籤自動歸業務線，Celery 任務中心能重試、取消、在 worker 中斷後恢復。

## 對照規劃文件的驗收標準

| 驗收標準 | 怎麼證明 | 結果 |
| --- | --- | --- |
| 同一份 Snapshot 跑兩次不會產生新變更 | `test_reconcile.py::test_first_run_creates_and_second_identical_run_changes_nothing`；verify_collect 對四個模擬器各跑第二次 | 通過：四個來源第二次都是 0 筆新增／更新／消失，變更紀錄總數不變 |
| 雲主機被刪後下次採集產生「消失」 | `test_collectors.py::test_terminated_aws_instance_is_gone_on_the_next_run`（moto）；verify_collect 在 moto 終止一台、阿里雲模擬器釋放一台 | 通過：各 1 筆「消失」，資料列保留並標 `gone_at` |
| 有 business tag 的雲主機自動掛到對應業務線，沒有的進「未歸屬」 | `test_reconcile.py` 的歸屬測試；verify_collect 檢查 `pay-api-tokyo-01` → 支付 / 支付 API / prod、`tmp-tokyo-01` → 未歸屬 | 通過；名稱前綴規則（`bastion-`）優先於標籤也驗過 |
| AWS 和阿里雲的資源在同一份清單、同一種欄位；CI 不需要任何雲端金鑰 | `test_collectors.py::test_aws_and_aliyun_land_in_the_same_fields`、`test_aws_and_aliyun_show_up_in_one_resource_list`；e2e 雲資源頁同時看到兩家 | 通過；CI 只用 moto（程序內）、自寫阿里雲模擬器（程序內）、vcsim 和 Redfish Mockup（容器） |
| 任務失敗重試 3 次並記錄原因 | `test_jobs.py::test_failure_is_retried_three_times_with_each_reason_then_failed`；verify_collect 對連不到的位址 | 通過：3 次、每次原因都在日誌；設定錯誤（同一個雲帳號兩個來源）第 1 次就停並說明 |
| worker 被殺掉後狀態不會卡在「執行中」 | verify_collect 在任務執行中 `docker compose kill worker` → reaper 重新排隊 → `start worker` | 通過：任務回到排隊中、日誌寫「worker 中斷」，在重啟的 worker 上第 2 次完成 |

## 驗了什麼

| 項目 | 怎麼驗 | 結果 | 證據 |
| --- | --- | --- | --- |
| 後端 | `just test`（pytest） | 268 個通過、3 個略過（vcsim、Redfish 沒開時略過；CI 會開） | 測試輸出 |
| 前端 | `pnpm vitest run`、`pnpm type-check`、`pnpm ci:lint` | vitest 12 個通過，其餘無錯 | 測試輸出 |
| 乾淨環境 | `scripts/verify.sh` doctor | schema 2.0.0-phase2、種子 592 筆 + 4 個來源、模擬器已填資料、worker 在跑 | `verify-evidence/phase2-review/` |
| 第一期 API 旅程 | `verify_api.py` | 30 項通過（沒有退步） | `api.jsonl` |
| 第二期 API 旅程 | `verify_collect.py`，對真的模擬器 | 58 項通過 | `collect.jsonl`、`collect-summary.json`、`sim-drift.txt` |
| 瀏覽器旅程 | Playwright 4 支（第二期 2 支） | 全部通過 | `collect-jobs.png`、`collect-job-detail.png`、`collect-changes.png`、`cloud-one-list.png`、`virtualization-vcsim.png`、`ops-changes-scoped.png` |
| 資料庫讀回 | `psql` | 任務與變更紀錄的筆數和 API 一致（新增 53、消失 2、更新 2） | `db-jobs.txt`、`db-changes.txt` |
| 耗時 | 任務的開始和結束時間 | 每次採集 0.04–1.7 秒（Redfish 1 台、vcsim 12 台 VM、moto 14 筆、阿里雲 13 筆；在同一台機器上的容器） | `collect.jsonl` |

## 對抗審查

照 AGENTS.md 開三個獨立審查者，各在自己的 worktree 和資料庫，只回報有執行證明的問題。

| 焦點 | 成立的發現 | 處理 |
| --- | --- | --- |
| 權限範圍 | 業務線層級的管理員能把平台憑證（`credential_env`）配上自己的位址，按採集就把帳密送出去；業務線來源能用自然鍵搶走別條業務線或「未歸屬」的資源、同名的 vCenter；錯誤訊息說出範圍外的資源和來源名稱；id 篩選參數對「範圍外」和「不存在」回不同狀態碼；業務線來源帶進來的雲帳號、VPC 名稱別條業務線看得到；變更紀錄和資源露出看不到的來源名稱、資源搬走前的業務線名稱；歸屬規則露出別條業務線的節點名稱 | 位址和憑證只有公司層的 `collect.change` 能設，前綴限定 `XCMDB_`；業務線來源只碰自己業務線內的資料，其他略過並計數、不說名稱，新資源落在自己業務線；不接管別人的 vCenter 和雲帳號；篩選改純數字；名稱看不到就顯示「（範圍外）」；業務線帶進來的雲帳號和 vCenter 只給該業務線看；規則依目標節點過濾、修改要公司層 |
| 資料完整性 | 兩個 vCenter 有同名 ESXi 時會互搶同一筆主機；對帳超過判定時間時 reaper 重排、第二個 worker 認領，和進行中的對帳死結，好的結果被回滾；同 vCenter 不同資料中心的同名叢集、叢集互換名稱會讓來源永遠失敗；同一份結果有重複叢集會建兩筆；過長或空的名稱讓整次失敗；IPv6 zone 和字串數字讓同樣的上游每次都「更新」；未知的電源狀態被記成關機；對帳中取消會說要停卻成功；`start_job` 某些情況無限遞迴；停用的來源還會跑排隊中的任務 | ESXi 只在自己的 vCenter 內比對，名稱改成叢集內唯一；心跳改成獨立執行緒、認領只鎖 job 列、對帳開始時用（狀態, 次數）做 fencing，也檢查取消；叢集名稱衝突時加上來源端 ID，下一次收斂；結構物件去重；上游值依欄位整理；電源未知就保留；`start_job` 只重試一次；停用的來源不跑 |
| 採集器與前端 | 這個審查者沒有跑成：執行環境的自動權限檢查擋下了它（任務內容包含 SSRF 和憑證外洩的探測），我沒有換別的方式重跑 | 憑證和 SSRF 的部分由權限審查者涵蓋並修好；前端靠 Playwright 和 vitest。採集器的逾時、分頁、錯誤訊息是否含金鑰，見下面「沒驗到的」 |

所有成立的發現都轉成了正式測試：`backend/tests/test_review_phase2.py`、`test_review_phase2_races.py`（真的執行緒 + 真的交易重現 reaper 和第二個 worker 搶同一個任務）。審查都用 Claude Opus。

## 驗證過程自己抓到的

- 任務頁「最近一次」停在「執行中」：兩個清單共用一個「有沒有進行中的任務」旗標，TanStack Query 只在該查詢自己抓完後才重算輪詢間隔。改成各看各的資料（Playwright 抓到）。
- 第一版的 reaper 是 Celery task：唯一的 worker 被殺掉，就沒有人跑 reaper。改成獨立程序（殺 worker 的驗證抓到）。
- 兩個來源指向同一個雲帳號會在對帳時撞唯一約束、重試三次才失敗。改成「一個雲帳號一個來源」，設定錯誤第一次就停。

## 影響範圍

- 讓採集安全的那一個事實：Collector 不碰資料庫，只有 `Reconciler.apply` 寫入，而且是一個交易、只動「這個來源回報過的資料」和它業務線內的資料。
- 證明：`test_failed_reconcile_writes_nothing`、`test_empty_result_after_many_is_refused_and_nothing_is_written`、`test_rows_the_source_never_reported_are_never_marked_gone`、`test_line_source_does_not_take_over_another_lines_or_unassigned_rows`；verify 裡種子資料的 592 筆在所有採集之後仍在（`db-readback.txt`）。

## 沒驗到的

- 採集器的對抗審查沒做成（見上）。已知沒有處理的：上游分頁回傳錯的總數時，阿里雲的迴圈可能少讀（會被當成部分結果，少掉的標成消失）；Redfish 一個來源底下所有伺服器的管理 IP 都記成來源位址；錯誤訊息是 SDK 原文截斷 500 字，沒有逐一確認不含金鑰（moto 和模擬器的錯誤裡沒有看到）。
- 公開版用的輕量模擬器（不起四個容器）延到第六期公開上線時做。
- 只在 Linux 容器驗過，沒在 macOS Docker Desktop 上跑 `docker compose up --build`。
- 大型 vCenter（上萬台 VM）的對帳時間沒量；目前是整份 Snapshot 一次對帳。
- 叢集、ESXi、Region、VPC 在上游消失不會標成消失，只有資源會。

## 給人驗收的步驟

見 XCMDB v2 第二期驗收清單（Claude 文件），或 `.claude/skills/verify-xcmdb/features/collect.md`。
