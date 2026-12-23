# 驗收紀錄：第五期（納管狀態、負載、拓樸圖）

- 日期：2026-12-23
- 分支：v2
- 目標：主機上的 agent 用簽章回報負載、進程、監聽埠，XCMDB 標出已納管／失聯／未納管，主機頁看 7 天內的曲線；從業務線、網路、虛擬化、雲端四個角度畫拓樸圖。全部依 RBAC × 業務線範圍過濾，只用模擬資源。

## 對照規劃文件的驗收標準

| 驗收標準 | 怎麼證明 | 結果 |
| --- | --- | --- |
| 重送同一個 agent 請求被拒絕；時間戳過期 5 分鐘以上被拒絕 | `test_agents.py`（重放、±301 秒、竄改內容、錯金鑰、路徑不同、奇怪的時間戳）、`verify_agent.py` 第 3 段（用 agent 自己的簽章程式對整套 compose 送） | 通過：第二次 401「nonce 已使用過」，±301 秒 401「時間戳超出允許範圍」，290 秒內接受；簽章錯的請求不會用掉 nonce；12 條執行緒同時送同一個請求只有 1 個成功（審查者重現） |
| 停掉一個 agent，5 分鐘後變「失聯」 | `test_agents.py::test_silent_agent_becomes_lost_after_five_minutes`（4 分 50 秒還在、5 分 10 秒失聯）、`verify_agent.py` 第 4 段（`docker compose stop fakehost-5`，verify 環境門檻 20 秒） | 通過：18 秒後變失聯，start 之後回到已納管 |
| 7 天前的負載被清掉 | `test_agents.py::test_samples_older_than_seven_days_are_purged`、`verify_agent.py` 第 5 段（psql 插 8 天和 6 天前的紀錄，跑 `agent_sweep`） | 通過：8 天的刪掉、6 天的留著；資料庫裡最舊的負載是 7 天內 |
| 約 250 個節點的拓樸 2 秒內畫完，點節點跳到詳情 | `e2e/monitor.spec.ts`（讀畫面上的 `data-ms`：elk 排版＋Vue Flow 畫完並量好尺寸＋fit） | 通過：網路 160 個節點 0.8–1.0 秒、支付業務線 194–209 個約 1.1 秒；更大的虛擬化視圖 329–352 個 1.0–1.7 秒（上限設 3 秒）；點雲主機節點打開主機頁 |

規劃裡確認過的其他要求：「有沒有被託管」＝納管狀態，清單、儀表板、拓樸都用顏色標出（資源清單「納管」欄和篩選、儀表板卡片、拓樸節點左邊色條）；agent 回報負載、記憶體、網路、前 20 個進程和監聽埠，主機頁有曲線和進程表；資料只留 7 天在 PostgreSQL；示範的模擬 agent 間隔可設成 5 分鐘（`AGENT_SIM_INTERVAL`），失聯門檻自動放寬到兩倍間隔。

## 驗了什麼

| 項目 | 怎麼驗 | 結果 | 證據 |
| --- | --- | --- | --- |
| 後端 | `uv run pytest`（本機沒開 vcsim、Redfish、假主機，10 個模擬器測試跳過；CI 會跑） | 485 個通過，第五期的 `test_agents.py`、`test_topology.py` 51 個 | 測試輸出 |
| agent 套件 | `agent/tests`（簽章、報告形狀、不收命令列、壞掉的金鑰檔） | 5 個通過 | 測試輸出 |
| 前端 | `pnpm vitest run`、`pnpm type-check`、`pnpm ci:lint` | vitest 18 個通過（新增曲線元件 4 個），其餘無錯 | 測試輸出 |
| 乾淨環境 | `scripts/verify.sh` doctor | schema 2.0.0-phase5、種子 598 筆資源、Agent 40（失聯 2）、agent-sim 在跑 | `verify-evidence/p5-run5/` |
| 第一到四期旅程 | `verify_api.py`、`verify_collect.py`、`verify_flow.py`、`verify_config.py` | 30 + 58 + 34 + 40 項通過（沒有退步） | `*.jsonl`、`*.log` |
| 第五期 API 旅程 | `verify_agent.py` | 32 項通過：種子範圍、5 台假主機的真 agent 已納管（讀回 sshd 和 22 埠）、註冊只顯示一次 secret、重放、過期、錯金鑰、撤銷、失聯再恢復、7 天清理、拓樸範圍、稽核 | `agent.jsonl`、`agent.log`、`agent-results.json` |
| 瀏覽器旅程 | Playwright 14 支（第五期 6 支） | 全部通過 | `monitor-dashboard.png`、`monitor-lost-host.png`、`monitor-host-real-agent.png`、`topology-ops-business.png`、`topology-ops-network-masked.png`、`topology-admin-virtualization.png`、`topology-admin-network.png` |
| 資料庫讀回 | `psql` | 納管：已納管 38、失聯 2、未納管 613；負載紀錄 11,130 筆，日期 12/17–12/23 | `db-managed.txt`、`db-samples.txt` |
| 遷移 | `makemigrations --check`、`seed_demo --reset` | 沒有漏掉的遷移；重建種子成功（含連線和 agent） | `test_misc.py`、本機重跑 |
| 契約 | `just api` | `openapi.yaml` 和前端產生的 client 一起提交 | `test_committed_openapi_schema_is_up_to_date` |

## 對抗審查

照 AGENTS.md 開三個獨立審查者，各在自己的 worktree 和資料庫，只回報有執行證明的問題。成立的發現都修了，重現轉成正式測試；在修之前的 commit eaa3c68 上跑，新加的後端測試全部失敗（10 支 agent、4 支拓樸），修完全部通過。

| 焦點 | 成立的發現 | 處理 |
| --- | --- | --- |
| 權限範圍 | 業務線視圖會印出別條線自己的採集來源帶進來的 ESXi 名稱、IP 和雲帳號名稱，虛擬化和雲端視圖反而把你自己在上面的主機整個拿掉；`/agents?resource=` 對範圍外和不存在的 id 回不同狀態碼（存在與否的探測）；只有 `resource.view` 的 Token 看得到機櫃名稱、只有 `agent.view` 的看得到主機名稱和業務線 | 這類平台物件一律換成「範圍外的平台」，你的主機留著掛在下面；`resource` 篩選改成純數字比對；機櫃要 `idc.view` 才有名字；agent 清單再和 `resource.view` 取交集 |
| 協定與資料完整性 | 曲線 API 每個點都晚 8 小時（`EXTRACT(EPOCH)` 用了台北的牆上時間）；超長或非 ASCII 數字的時間戳標頭會 500；撤銷（或重新註冊）和回報同時發生時，主機永遠停在已納管、或新金鑰被舊報告的資料蓋掉；超大的記憶體或進程數會 500；巡檢和回報同時發生時剛回報的主機被標失聯；agent 自稱間隔 3600 秒可以裝活 2 小時；模擬 agent 不重讀金鑰檔 | 用 UTC 取 epoch；時間戳只收 1–12 位 ASCII 數字；回報時鎖住 agent 列、金鑰被撤銷或換掉就拒收，撤銷也鎖同一列，巡檢多一步把沒有有效 agent 的主機設回未納管；序列化器加上限；巡檢改成一個條件式 UPDATE；失聯門檻上限 15 分鐘；模擬 agent 在金鑰檔變更時重讀 |
| 前端、agent、compose | 曲線時間軸也差 8 小時（同一個後端問題）；每台假主機都掛著整個金鑰 volume，讀得到另外 37 台的 secret，檔案 0644；只有一個點的曲線什麼都不畫、e2e 還是過；曲線用樣本順序而不是時間當橫軸，空檔不見、右邊不是「現在」；從別的分頁切到業務線會畫全公司 722 個節點（3–4 秒）；壞掉的金鑰檔或代理回的 HTML 會讓 agent 當掉；失聯門檻不到一分鐘時顯示「0 分鐘」；找不到的主機頁顯示錯的訊息；撤銷後還顯示舊的進程表；儀表板的「未納管」把交換器、資料庫也算進去 | 金鑰改成每台一個目錄、compose 用 `volume.subpath` 只掛自己的，模擬主機的只給 agent-sim，檔案 0600，compose 另設 `AGENT_MASTER_KEY`；單點畫成一個點、e2e 改成檢查真的有線（1 小時視圖）；橫軸改成 [現在 − N 小時, 現在]，空檔斷線；切分頁也套用預設業務線；agent 對壞檔和非 JSON 回應容錯；門檻不到 2 分鐘顯示秒；找不到主機顯示錯誤；撤銷後只留歷史曲線並說明；儀表板只算主機 |

審查確認沒問題的：查詢字串、大小寫標頭、URL 編碼路徑都繞不過簽章；12 條執行緒同時重放只有 1 個成功；簽章錯不會用掉 nonce；body 超過 256 KB 拒收；secret 不在資料庫、log、瀏覽器儲存裡，關掉對話框就從畫面消失；agent 回報的主機名稱、進程名稱塞 `<img onerror>` 都當文字顯示（沒有 `v-html`）；範圍外的 agent 詳情、曲線、撤銷都和不存在一樣回 404；網路視圖的遮罩節點沒有名稱、IP、埠、id，也不會往下帶出別條線的伺服器；30 秒自動更新只重新上色、不跳回原點。

## 影響範圍

- 讓這個改動安全的那一個事實：**一筆回報只有在它的簽章用「現在仍有效」的那把金鑰算出、時間戳在 ±5 分鐘內、nonce 第一次出現時才會被寫入，而且寫入時再鎖一次 agent 確認金鑰沒被撤銷**；看得到這些資料的人，範圍不會超過他對那台主機的 `resource.view`。
- 怎麼證明的：`test_agents.py` 的重放、時間戳、竄改、撤銷競態、換金鑰競態、範圍與 Token 測試；`verify_agent.py` 對整套 compose（經過 nginx）用 agent 自己的簽章程式重現；`test_topology.py` 的範圍測試（遮罩、別條線的平台、機櫃權限）。

## 沒驗到的

- 告警、長期效能趨勢、WebSocket 即時推送、LLDP 自動發現、拓樸拖拉編輯：規劃上就延後（負載只留 7 天，CMDB 不做監控系統）。
- 真的主機：agent 只在假主機容器（Alpine，看到的是容器裡的進程、整台機器的 load 和記憶體）和 `agent/tests` 跑過；沒在一般 Linux 伺服器上用 pipx 裝起來跑過。
- 公開 demo 的設定（每 5 分鐘回報、`AGENT_MASTER_KEY` 用真的值、只收內建模擬 agent 的金鑰）屬於第六期上線時再做。
- 拓樸速度是本機沙盒（4 核、整套 20 個容器在跑、無 GPU 的 headless Chromium）的數字，不同機器會有差異。
- 30 秒自動更新時，節點組合不變的話不會更新節點名稱（要切換視圖或重新整理）。
- 未知的 `POST /api/v1/...` 路徑（例如多一個結尾斜線）回 Django 的 CSRF 403 頁面而不是 JSON 404：第一期就有的行為，留給之後處理。
- 沙盒環境沒有 apk/apt，本機的假主機和後端映像是外觀相同的替代品；repo 裡的 `deploy/fakehost/Dockerfile`（Alpine 的 py3-psutil、py3-httpx）由 CI 實際建置和驗證。

## 給人驗收的步驟

照 `.claude/skills/verify-xcmdb/features/agents.md` 和 `topology.md`：

1. `docker compose up --build`，用 `ops` 登入：儀表板「納管狀態」有已納管、失聯 1、未納管。
2. 「資源清單」搜 `pay-api-prod-web-01` → 詳情「負載與進程 →」：已納管、曲線、進程裡有 sshd、監聽 22。
3. `docker compose stop fakehost-5`，5 分鐘後 pay-api-staging-web-02 變失聯；start 後回來。
4. 「拓樸圖」業務線視圖：支付 → VM、實體機、雲主機 → ESXi、機櫃；網路視圖：交換器是「範圍外的設備」；點主機打開它的頁面。
5. 換 `admin` 看虛擬化視圖（約 330 個節點）和網路全圖，右上角顯示節點數和畫圖時間。
