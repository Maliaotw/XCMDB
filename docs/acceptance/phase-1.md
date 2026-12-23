# 驗收紀錄：第一期（核心模型 + RBAC）

- 日期：2026-12-23
- 分支：v2（本機，尚未推上 GitHub）
- 目標：機房到 VM、雲帳號到雲主機兩條資源鏈，業務線樹，RBAC × 業務線範圍貫穿所有 API，Vue 前端的清單、詳情和機櫃圖，docker compose 一鍵起來。

導入 pstack 流程後，第一期照 AGENTS.md 重新走一次：先做對抗審查、修掉成立的問題，再用 verify-xcmdb 在乾淨的環境上從頭驗。

## 驗了什麼

| 項目 | 怎麼驗 | 結果 | 證據 |
| --- | --- | --- | --- |
| 後端行為 | `just test`（pytest） | 168 個通過，含每個 ViewSet 的範圍矩陣、結構檢查、併發搶 U 位、併發 refresh | 測試輸出 |
| 前端 | `pnpm vitest run`、`pnpm type-check`、`pnpm ci:lint`、`pnpm build-only` | vitest 9 個通過，其餘無錯 | 測試輸出 |
| 乾淨環境啟動 | `scripts/verify.sh launch` + `doctor` | 約 10 秒可用，種子 592 筆，schema 版本正確 | `verify-evidence/phase1-review/` |
| API 旅程 | `scripts/verify_api.py`（30 項） | 全部通過 | `api.jsonl`、`api-summary.json` |
| 瀏覽器旅程 | Playwright 2 支，在真的 Chromium | 全部通過 | `ops-resources.png`、`ops-rack-masked.png`、`ops-rack-after-racking.png`、`admin-unassigned.png` |
| 資料庫讀回 | `psql` 依類型計數 | 與種子一致：伺服器 120、網通 30、儲存 10、其他 20、VM 300、雲主機 100、雲資料庫 12 | `db-readback.txt` |
| 登入節流跨 worker | 經 nginx 送 14 次錯誤登入，每次換 X-Forwarded-For | 第 11 次起 429；登入紀錄的 IP 是真的來源 | 指令輸出 |
| 效能 | 經 nginx 量 `resources?node=<公司>&page_size=100` | 約 50 毫秒（門檻 300 毫秒），種子規模 592 筆 | 指令輸出 |

## 對抗審查

三個審查者各在自己的 worktree 和資料庫，只回報有實際執行證明的問題。15 項全部重跑確認成立，都已修好並轉成正式測試（`backend/tests/test_review_findings.py`、`frontend/src/__tests__/http-refresh.spec.ts` 等）。

| 焦點 | 成立的發現 | 處理 |
| --- | --- | --- |
| 權限範圍 | U 位衝突訊息會說出範圍外設備名稱；VM 的資源鏈露出範圍外 ESXi 實體機名稱和 id；指派到範圍外節點的 403 會說出節點名稱，也能用 403/400 差異試出節點是否存在；沒有任何綁定的使用者能列出所有帳號；ESXi 清單露出範圍外實體機 id | 訊息不帶名稱；資源鏈遮蔽；節點欄位只接受看得到的節點，範圍外和不存在回一樣的 400；`/users` 要有範圍；ESXi 清單只在範圍內才給 id |
| 資料完整性 | `u_height=0` 回 409「衝突」；同時移動父節點時子節點路徑會過期；只有部分資料時 `seed_demo` 會當掉；刪除有角色綁定的節點會悄悄刪掉授權 | 改回 400；儲存時鎖住並重讀父節點路徑；有任何資料就略過；角色綁定改成保護節點（409） |
| 登入與前端 | 直接打 Django 換 X-Forwarded-For 能繞過登入節流、偽造登入紀錄 IP；節流計數在每個 gunicorn worker 各算一份；同一個 refresh token 同時送出能換到多組 token；未知的 /api 路徑回 HTML；JSON 格式錯誤等訊息是英文；前端在特定時序會重複 refresh、重複跳登入頁 | 只信任 `NUM_PROXIES` 層代理；節流改用共用的資料庫快取；refresh 輪替改成鎖定後檢查並作廢；未知路徑回 problem+json；補中文訊息；前端記下送出時的 token，失效通知只發一次 |

審查都用同一個模型（Claude Opus）跑。pstack 建議的多家模型交叉審查（Fable、Gemini）這次沒有做。

## CI 抓到的問題

推上 GitHub 後第二次 CI 跑出一個不穩定的失敗：兩個人同時把設備放進同一個 U 位時，PostgreSQL 有時會把其中一個判成死結，而不是排他約束違反。經 API 的話，輸的那一方會拿到 500。

- 根因：兩筆插入在 GiST 排他索引上互相等待，資料庫只能中止其中一筆。
- 修法：上架和修改設備時，先依 id 順序鎖住相關機櫃，同一個機櫃的寫入改成一個接一個檢查，輸的一方拿到友善的 400；資料庫的死結和序列化錯誤另外對應成 409「請重試」。
- 證明：新增 `test_concurrent_racking_via_api_gives_one_201_and_one_friendly_400`，連跑 10 次都過；把鎖拿掉後 5 次全失敗。

同一輪也發現驗證腳本本身的兩個問題：`curl | grep -q` 在 `pipefail` 下會因為 grep 提早結束而誤判失敗；`all` 用 `&&` 串步驟，健康檢查失敗時仍印出「verified」。兩個都已修正；故意讓健康檢查失敗時，腳本現在以非 0 結束、不印 verified（已試過）。

## 影響範圍

- 讓範圍控管安全的那一個事實：每個 router 上的 ViewSet 都繼承 `ScopedViewSetMixin`，而且都在範圍測試矩陣裡。
- 證明：`backend/tests/test_structure.py` 會列舉 router 和所有 URL，少一個就失敗。拿掉 `vms` 的測試時它確實會失敗（已試過）。

## 沒驗到的

- 種子資料裡沒有「公司層唯讀 + 業務線維運」這種組合的帳號，所以「看得到但不能改的節點回 403」只在後端測試裡驗，沒在真的環境走過。
- 只在 Linux 容器驗過，還沒在 macOS 的 Docker Desktop 上從 `docker compose up --build` 跑一次。

## 給人驗收的步驟

見 [XCMDB v2 第一期驗收清單](https://claude.ai/artifact/EnWvKsYRWjLfBZctz66e35)，或 `.claude/skills/verify-xcmdb/features/` 各檔。
