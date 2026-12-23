# AGENTS.md：XCMDB 的開發流程

給在這個 repo 工作的 AI agent（Claude Code、Cursor、Codex…）和人看的規則。流程改寫自 Lauren Tan 的 [pstack](https://github.com/cursor/plugins/tree/main/pstack)（MIT，見 [docs/pstack-NOTICE.md](docs/pstack-NOTICE.md)）：用固定步驟、驗證標準和對抗審查，確保功能是「可驗證地做完」，不是「看起來寫完了」。

## 做完的定義

一個功能只有在下面全部成立時才算做完。缺一項就是沒做完，回報時要明講缺哪一項。

1. **在真的介面上證明過**：用 `scripts/verify.sh`（或 verify-xcmdb skill）啟動乾淨的環境、照使用者的路徑操作、留下證據。只跑 build、只跑單元測試、「應該可以」都不算。
2. **測試先紅後綠**：修 bug 先寫會失敗的測試再修；新功能的測試斷言使用者看得到的行為，不斷言內部實作。
3. **權限範圍有測試**：碰到任何 API，`backend/tests/test_scope.py` 和 `test_structure.py` 要涵蓋它（範圍外看不到、範圍內才能改）。
4. **對抗審查過**：見下面第 6 步。只有用實際執行證明的問題才算數。
5. **驗收紀錄**：在 `docs/acceptance/` 寫一份（照 `TEMPLATE.md`），列出驗了什麼、怎麼驗、證據在哪、還沒驗的是什麼。
6. **契約同步**：改了 API 就跑 `just api`，`backend/openapi.yaml` 和 `frontend/src/api/generated` 一起提交。

## 功能流程（改寫自 pstack 的 Feature playbook）

開工前把這些步驟抄進待辦清單，依序做，每步結束都有一個可以重跑的檢查。

1. **說清楚目標**：一句話寫下使用者要的結果，和能達成它的最小改動。
2. **追現有系統**：讀相關的 model、`apps/rbac/drf.py` 的範圍規則、`docs/adr/`。不清楚就去讀程式，不要猜。
3. **先定資料形狀**：先寫 model、狀態、表格或型別，再寫邏輯。用結構表達規則（約束、狀態機、對照表），不要散落 if。
4. **寫失敗的測試**：寫出描述目標行為的測試，跑一次確認它紅。
5. **實作**：最小的改動讓測試變綠。每個小單位做完就驗、就 commit（一個 commit 一件事、可以單獨驗證）。
6. **對抗審查**（pstack 的 interrogate）：開 2 到 3 個獨立審查者，各自在自己的 worktree、自己的資料庫裡，分別專攻「權限範圍」「資料完整性」「登入與前端」。每個發現都要附可重跑的指令和輸出，沒跑過的不算。審查者只回報、不改檔；主流程重跑每個發現，留下成立的，修掉並把重現測試轉成正式測試。
7. **影響範圍**（pstack 的 blast-radius）：找出這個改動「為什麼是安全的」那一個事實，用一段會跑的測試或腳本證明它。
8. **在真的介面上驗證**：`scripts/verify.sh all`，證據在 `verify-evidence/<run>/`。UI 改動要走過改到的畫面；API 改動要讀回資料庫或 API 的值；遷移要用真的資料重放。
9. **寫驗收紀錄並交付**：`docs/acceptance/<功能>.md`，回報時先講結果，再講沒驗到的。

## 修 bug 流程

1. 先重現：寫會失敗的測試或腳本，貼出輸出。
2. 追到根因：從症狀往回找第一個出錯的地方，在那裡修，不在症狀上加防護。
3. 修完重跑同一個重現，再跑 `just test` 和 `scripts/verify.sh all`。

## 驗證要對應改動

| 改了什麼 | 怎麼證明 |
| --- | --- |
| API | 用 `scripts/verify_api.py` 的方式真的打 API，寫入後再讀回來 |
| 畫面 | Playwright 走過改到的流程，截圖存證 |
| 權限 | 用兩個不同範圍的帳號各跑一次，範圍外要 404 或被遮蔽 |
| 資料庫約束 | 繞過應用層直接寫入，確認資料庫會擋 |
| 遷移 | `makemigrations --check`，並在有種子資料的庫上跑一次 |
| 效能數字 | 寫下量了什麼、在哪量、資料量多少；說明數字的瓶頸在哪 |

## 原則（摘自 pstack 的 principles）

- **Prove It Works**：對真的東西驗證，不用替代指標。檢查失敗時先懷疑檢查方法。
- **Fix Root Causes**：從症狀追到第一個出錯的地方修。
- **Test Behavior, Not Implementation**：測試斷言使用者看得到的結果，內部重構不該讓測試壞掉。
- **Model the Domain**：用 model、約束、registry 表達規則（例如 U 位排他約束、權限碼 registry）。
- **Boundary Discipline**：驗證放在邊界（serializer、資料庫約束），內部信任型別。
- **Make Operations Idempotent**：種子、採集、遷移重跑要得到同樣結果。
- **Subtract Before You Add**：先刪不需要的，再在簡單的基礎上加。
- **Encode Lessons in Structure**：同一條提醒寫第二次時，改成測試、lint 或約束（例如 `test_structure.py` 檢查每個 ViewSet 都有範圍）。
- **Sequence Work into Verifiable Units**：小單位、每個都有檢查、驗過再做下一個。

## 什麼要先問人

可以直接做：讀程式、跑測試、在本機分支 commit、開 worktree、起本機容器。

一定先問 Maliao：推到 GitHub（repo 是公開的）、開 PR、改 main、刪資料或 volume 以外的東西、任何要花錢或碰真實雲端／vCenter／iDRAC 的操作（這個專案一律用模擬器）、放任何真的金鑰進 repo。

## 常用指令

```bash
just test          # 後端 pytest + 前端 vitest + vue-tsc
just lint          # ruff + oxlint + eslint
just api           # 重產 openapi.yaml 和前端 client
just verify        # scripts/verify.sh all：乾淨環境 → 健康檢查 → API 與瀏覽器旅程 → 留證據 → 清掉
```

完整的驗證說明在 `.claude/skills/verify-xcmdb/SKILL.md`（Cursor 從 `.cursor/skills/` 讀同一份）。

## 如果你裝了 pstack

在 Claude Code 裡：`/plugin marketplace add cursor/plugins`，再 `/plugin install pstack@cursor-plugins`，跑 `/pstack:setup-pstack`。之後可以用 `/pstack:interrogate`、`/pstack:blast-radius`、`/pstack:maintain-verification-skill` 等。pstack 的自主規則若和上面「什麼要先問人」衝突，以這份檔案為準。
