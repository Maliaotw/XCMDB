# 公開 demo 的點擊流程（6 到 8 分鐘）

虛構公司「青石網路」的維運團隊。CMDB 本身的功能都是真的；連外部設備的部分是模擬：vCenter、iDRAC、AWS、阿里雲重播本機模擬器錄下來的回應，配置下發的主機是模擬的（內容存在資料庫），40 台主機的 agent 由 worker 模擬（簽章和真的 agent 一樣）。資料每天重置。

同一個流程寫成了瀏覽器測試：`frontend/e2e-demo/story.spec.ts`（`scripts/verify_demo.sh story` 對本機或公開網址跑）。

| # | 做什麼 | 看到什麼 | 可以講的 |
| --- | --- | --- | --- |
| 1 | 登入頁按「維運（支付）」；再登出按「管理員」（30 秒） | ops 的儀表板只有支付的資源數；admin 看得到全公司、未歸屬數、機房和兩家雲的分布 | 權限是「角色 × 業務線節點」，一條規則貫穿所有資源（[ADR 0003](adr/0003-rbac-with-business-scope.md)） |
| 2 | 用 ops：資源清單 → 左邊樹點「支付 API」（30 秒） | 同一張表列出實體機、VM、AWS EC2、阿里雲 ECS | 統一資源索引（[ADR 0001](adr/0001-unified-resource-index.md)）；樹是 materialized path |
| 3 | 機房與機櫃 → 台北內湖 A01 → 點空的 U41 上架一台、指派給支付 prod；再下架（60 秒） | 別條線的設備顯示「已佔用（不在你的範圍）」；選到被佔的 U 位會被擋 | U 位排他是資料庫約束，不是前端檢查 |
| 4 | 切 admin：採集任務 → AWS、阿里雲各按「立即採集」→ 點任務看日誌 → 變更紀錄（60 秒） | AWS：`member-api-tokyo-02` 新增並依 tag 自動歸到會員 / 會員 API / prod，`tmp-tokyo-01` 消失；阿里雲：`tmp-test-sg` 消失、`content-sg-01` 變停止。再按一次：沒有任何變更 | Collector 只回 Snapshot，對帳引擎只寫差異，同一份跑兩次是 0 變更（[ADR 0005](adr/0005-collector-snapshot-reconcile.md)）；公開版重播錄好的模擬器回應，本機是對 vcsim / moto 真的連 |
| 5 | 切 ops：VM 申請 → 申請一台 → 切 admin：審批 → 核准 → 回 VM 申請看「完成」→ 稽核時間軸搜它的名稱（60 秒） | 新 VM 出現在支付 API 底下；時間軸串起建立、送出、核准、佈建 | 狀態機 + 審批只能決定一次、不能審自己；稽核表資料庫層擋修改刪除（[ADR 0007](adr/0007-approvals-and-provisioning.md)） |
| 6 | 切 ops：配置下發 → 模板 → nginx 站台設定「下發」→ 選支付 API / staging → dry-run → 展開看差異 → 轉成正式下發（60 秒） | 2 台主機逐台的 diff（v2 加了 gzip）；正式下發後逐台結果。選 prod 會先等審批 | 模板是沙盒渲染的資料、版本即回滾；本機版是真的 Ansible 對 5 台 SSH 容器（[ADR 0008](adr/0008-config-push-templates-as-data.md)） |
| 7 | Agent 與納管 → 點一台主機；拓樸圖 → 業務線視圖選支付（60 秒） | 負載曲線、前 20 個進程、監聽埠、納管狀態；支付 API 跑在哪些 ESXi、哪些機櫃 | HMAC + 時間戳 + nonce 擋重放（[ADR 0009](adr/0009-agent-signing-and-managed-state.md)）；後端算圖、前端只畫（[ADR 0010](adr/0010-topology-views.md)） |
| 8 | `/api/docs`；README 的架構圖和 ADR（30 秒） | Swagger，schema 進版控、CI 比對 | 前端型別從 OpenAPI 產生；為什麼不用微服務、不用 Kubernetes |

## 第一次打開

免費主機閒置 15 分鐘會休眠，喚醒要等 Render 的等待頁加上約半分鐘的啟動。面試前先打開一次。第 6 步如果有人已經把 v2 推過了，dry-run 會正確地說「沒有變更」；選 prod 或改用 sshd 模板也能示範。
