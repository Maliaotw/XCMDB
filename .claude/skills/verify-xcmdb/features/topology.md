# 拓樸圖（第五期）

四種視圖，只看不改：業務線（服務 → VM、實體機、雲主機 → ESXi、機櫃、Region）、網路（核心 → 匯聚 → ToR → 伺服器、儲存）、虛擬化（vCenter → 叢集 → ESXi → VM）、雲端（雲帳號 → Region → VPC → 雲主機、雲資料庫）。節點顏色是納管狀態，點主機開主機頁。

## Sub-features

- `topology.scope`: ops 的網路視圖裡，支付伺服器的上游交換器是「範圍外的設備」（沒有名稱、IP、埠）；業務線視圖只有支付的資源；別條線自己的採集來源帶進來的 vCenter、雲帳號不顯示，但你在上面的主機還在（掛在「範圍外的平台」下）。
- `topology.speed`: 約 250 個節點 2 秒內畫完（`data-ms` = elk 排版 + Vue Flow 畫完並量好尺寸 + fit）；admin 的虛擬化視圖約 330 個節點，上限 3 秒。
- `topology.click`: 點有 resource_id 的節點 → `/hosts/<id>`；遮住的節點點不了。
- `topology.filters`: 業務線樹、機房（網路和業務線視圖）；換到業務線視圖時預設第一條看得到的業務線，不畫全公司（約 720 個節點）。

## How to get to it (user POV)

左邊選單「拓樸圖」；網址 `/topology?view=network&node=<id>&idc=<id>` 可以直接分享。

## Driving it

- API: `GET /api/v1/topology/<view>?node=&idc=`；`scripts/verify_agent.py` 第 6 段。
- Browser: `frontend/e2e/monitor.spec.ts`（讀 `topo-stat` 的 `data-nodes`、`data-ms`）。

## Gotchas

- 節點超過 2000 個會截斷（`truncated`），畫面提示用篩選。
- 30 秒自動更新只重新上色，不重新排版（不會跳回原點）。
