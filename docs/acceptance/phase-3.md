# 驗收紀錄：第三期（稽核、審批、VM 申請、權限管理介面）

- 日期：2026-12-23
- 分支：v2
- 目標：維運送 VM 申請 → 有審批權限的人核准 → 背景在 vCenter（本機 vcsim）建機 → 自動掛到申請的業務線；每個寫入都留下改不掉的稽核紀錄，和採集變更在同一條時間軸；管理員在畫面上管角色和授權；腳本用有範圍、會過期的 API Token。

## 對照規劃文件的驗收標準

| 驗收標準 | 怎麼證明 | 結果 |
| --- | --- | --- |
| ops 動別的業務線資源一律 403（或像不存在一樣 404） | `test_vm_requests.py`（範圍、審批、只能改自己的單）、`test_scope.py`、`test_audit.py::test_audit_rows_follow_the_line_at_the_time`、`test_review_phase3.py`；verify_flow 用真帳號打 | 通過：會員線的人看不到、核准不了支付的申請（404），沒有 `approval.decide` 的人 403，選範圍外的節點回 400（和不存在一樣） |
| 每個 ViewSet 都有權限測試 | `test_structure.py` 檢查每個 router ViewSet 都用 `ScopedViewSetMixin` 且列在測試矩陣或指明測試檔；三個新 ViewSet 各有專屬測試 | 通過 |
| 同一張申請單不能被核准兩次（並發測試） | `test_vm_requests.py::test_two_admins_approving_at_once_decide_it_once`：兩條真的資料庫連線用 Barrier 同時核准；verify_flow 再核准一次 | 通過：一個 200、一個 409，稽核只有一筆核准；資料庫也擋自己核准自己（check constraint） |
| 申請到完成的整條流程有 Playwright 測試 | `frontend/e2e/vm-request.spec.ts` | 通過：ops 填單送出 → admin 在審批頁核准 → 狀態變完成、佈建方式是 vcsim → 點進新 VM → 稽核時間軸看到 新增、送出、核准、佈建完成 和採集變更 |

## 驗了什麼

| 項目 | 怎麼驗 | 結果 | 證據 |
| --- | --- | --- | --- |
| 後端 | `just test`（pytest，vcsim 和 Redfish 容器開著） | 370 個通過、0 個略過 | 測試輸出 |
| 前端 | `pnpm vitest run`、`pnpm type-check`、`pnpm ci:lint` | vitest 12 個通過，其餘無錯 | 測試輸出 |
| 乾淨環境 | `scripts/verify.sh` doctor | schema 2.0.0-phase3、種子 593 筆（多一台由示範申請建出的 VM）、模擬器已填資料、worker 在跑 | `verify-evidence/p3-final/` |
| 第一、二期 API 旅程 | `verify_api.py`、`verify_collect.py` | 30 + 58 項通過（沒有退步） | `api.jsonl`、`collect.jsonl` |
| 第三期 API 旅程 | `verify_flow.py` | 34 項通過：vcsim 真的建出 VM、重複核准 409、下一次採集沿用同一筆、駁回與撤回、稽核串起來、資料庫拒絕改和刪稽核紀錄、Token 範圍、角色規則 | `flow.jsonl`、`db-audit-update.txt`、`db-audit-delete.txt` |
| 瀏覽器旅程 | Playwright 6 支（第三期 2 支） | 全部通過 | `vmr-form.png`、`vmr-submitted.png`、`vmr-approved.png`、`vmr-done.png`、`vmr-timeline.png`、`rbac-roles.png`、`rbac-effective.png` |
| 資料庫讀回 | `psql` | VM 申請：完成 3（vcsim 2、模擬 1）、待核准 1、駁回 1、撤回 1；稽核各動作筆數和 API 一致 | `db-vm-requests.txt`、`db-audit.txt` |

## 對抗審查

照 AGENTS.md 開三個獨立審查者，各在自己的 worktree 和資料庫，只回報有執行證明的問題。每個成立的發現都留成 `backend/tests/test_review_phase3.py` 裡的回歸測試。

| 焦點 | 成立的發現 | 處理 |
| --- | --- | --- |
| 權限範圍 | 同叢集 VM 名稱全公司唯一，會員線能試出支付的申請名稱；編輯草稿和送出＋核准同時發生時，舊資料整列寫回，把已核准的單改回草稿；資源被搬離某業務線後，原業務線看不到是誰搬的；授權清單的篩選參數對「範圍外」和「不存在」回不同狀態；VM 申請露出別條業務線專屬 vCenter 的叢集名稱；時間軸參數錯誤回 500；角色的授權數是全公司數字；移除授權不檢查自己有沒有那些權限 | 名稱改成「叢集＋環境」內唯一；編輯時鎖列、只寫表單欄位、只在還是草稿時寫；稽核多記「移出的業務線」，原業務線也看得到（去處顯示範圍外）；篩選改純數字；看不到的 vCenter 顯示「（範圍外）」；參數錯誤回 400；授權數只算看得到的；移除授權和授予用同一條規則 |
| 資料完整性 | 失敗後重試把次數歸零，舊的 worker 又能通過圍欄；建機時沒有心跳，慢的 CreateVM 會被 reaper 當成死掉、同時建兩台；冪等標記用字串包含比對，申請 29 會沿用申請 292 的 VM；採集在建機前讀取、建機後才寫入，新 VM 被標成消失；超過次數直接失敗時沒有原因也沒有稽核 | 次數只增不減，重試改成追加額度；建機期間用獨立執行緒打心跳；標記改成完整比對；對帳不把「讀取之後才出現」的資料標成消失；補上失敗原因和稽核 |
| 登入、前端、採集器與金鑰（第二期沒審到的部分也在這次涵蓋） | 業務線管理員能建不帶憑證的 AWS 來源，worker 會改用自己環境裡的雲端憑證；業務線使用者能新增平台層的機房和機櫃（只擋了修改）；業務線管理員能把用平台憑證的來源改成不驗證 TLS 或換協定；Django admin 登入不受登入限速、也不留紀錄；Redfish 會跟著 BMC 回的連結把帳密送到別台主機 | 雲端來源一定要指定憑證前綴，AWS 採集器沒憑證直接停（不退回環境憑證）；平台物件的新增也要公司節點；用平台憑證的來源，類型和 TLS、逾時只有平台管理員能改；admin 登入寫登入紀錄和稽核，nginx 對 `/admin/login/` 限速；Redfish 只跟同一台的相對連結 |

前端審查：沒有 `v-html` 或動態連結，access token 只在記憶體，登入後轉址不會跳到外站，按鈕權限後端都再檢查一次，沒有發現問題。

## 影響範圍

- 讓這個改動安全的那一個事實：每個會改狀態的動作都是「從預期狀態出發的條件式 UPDATE」（核准、送出、撤回、重試、佈建認領與完成），而佈建的圍欄是只增不減的次數；所以重複點擊、重送的 Celery 訊息、被 reaper 交給別人的舊 worker，都不可能把同一張單動兩次或建出第二台 VM。
- 怎麼證明的：`test_two_admins_approving_at_once_decide_it_once`（兩條連線同時核准）、`test_running_the_task_twice_builds_one_vm`、`test_retry_never_reuses_an_attempt_number`、`test_a_slow_build_keeps_its_heartbeat`、`test_an_edit_racing_submit_waits_for_it_instead_of_rewriting_it`。

## 沒驗到的

- LDAP（規劃寫可選）：這期沒做，留到需要時再加（OpenLDAP 容器在 CI 測）。
- 公開版用的輕量模擬佈建：沒有 vCenter 來源的叢集已經會走模擬，公開上線時（第六期）再確認。
- 兩套 XCMDB 對同一台 vCenter 建同名 VM、且申請編號相同的情況：標記沒有帶安裝識別碼，這種情況會被當成同一台；本機和示範都只有一套。
- 真的 vCenter：只對 vcsim 驗過（vcsim 不會回報 guest IP，所以 VM 的 IP 要等之後採集）。
- 速率限制在真的堆疊上被調高（旅程登入次數多）；實際限制值只在單元測試驗。
- macOS 上的 docker 沒試。

## 給人驗收的步驟

見 `.claude/skills/verify-xcmdb/features/approvals.md`。
