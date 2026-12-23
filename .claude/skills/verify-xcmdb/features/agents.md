# 納管狀態與負載（第五期）

主機上的 xcmdb-agent 每隔一段時間用 HMAC 簽章回報負載、前 20 個進程、監聽埠（硬體每 10 分鐘）。XCMDB 據此標出已納管（門檻內有回報）、失聯（回報過、超過門檻沒聲音）、未納管（沒有有效的 agent 或還沒回報過）。負載只留 7 天。

## Sub-features

- `agents.real`: 5 台假主機容器（`fakehost-1..5` = pay-api-prod-web-01..03、pay-api-staging-web-01..02）裡跑真的 agent → 主機頁「已納管」，進程有 sshd、監聽埠有 22，曲線有線。
- `agents.replay`: 同一個簽章過的請求送兩次 → 第二次 401「nonce 已使用過」；時間戳差超過 300 秒 → 401「時間戳超出允許範圍」；撤銷的金鑰 → 401。
- `agents.lost`: `docker compose stop fakehost-5` → 超過門檻（verify 環境 20 秒、預設 5 分鐘）變「失聯」；start 後回到「已納管」。
- `agents.purge`: 8 天前的負載紀錄被 `manage.py agent_sweep`（平常是 Celery beat 每小時）清掉，6 天前的留著。
- `agents.scope`: ops 只看得到支付線的 agent；viewer 看得到全部但不能註冊、撤銷；範圍外的 agent 詳情、曲線、撤銷都是 404。
- `agents.register`: 主機頁「註冊 Agent」→ secret 只顯示一次；撤銷後主機回到未納管，可以再註冊（新金鑰）。

## How to get to it (user POV)

儀表板「納管狀態」卡片；左邊「Agent 與納管」；資源清單的「納管」欄和篩選；資源詳情「負載與進程 →」打開主機頁 `/hosts/<id>`。

## Driving it

- API: `scripts/verify_agent.py --base … --evidence … --compose "docker compose -f compose.yaml -p xcmdb-verify"`（簽章用 `agent/xcmdb_agent/signing.py`，就是 agent 自己的程式碼）。
- Browser: `frontend/e2e/monitor.spec.ts`。

## Gotchas

- 金鑰在 `agentkeys` volume：`hosts/<主機>/agent.json`（每台假主機只掛自己的目錄）、`sim/sim.json`（只有 agent-sim 掛），檔案 0600；種子每次重建都換新金鑰，agent-sim 會自己重讀。
- 失聯門檻 = max(AGENT_LOST_SECONDS, 2 × agent 的回報間隔)，最多 AGENT_LOST_MAX_SECONDS（900）。
- 年輕的環境在 24 小時視圖（4 分鐘一桶）可能只有一個點，畫成一個點；要看線選「1 小時」。
