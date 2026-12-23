# XCMDB v2

機房資產 → 虛擬機、雲資源的 CMDB。每台實體機、VM、雲主機都掛在一個業務線節點上，權限是「角色 × 業務線範圍」，貫穿所有資源。

前後端分離：Django 6.1 + DRF 提供 `/api/v1`，Vue 3 + TypeScript 單頁應用；OpenAPI schema 進版控，前端型別與 Vue Query 函式由 Orval 從 schema 產生。示範資料是一家虛構公司「青石網路」，所有外部設備都用模擬資料，不需要任何付費帳號。

> 這是 v2 分支，從零重寫。舊版（Django 2.1 / Vue 2）留在 `main` 分支。

**公開 demo**：網址上線後補在這裡。登入頁按「以示範角色試用」，6 到 8 分鐘的點擊流程見 [docs/demo.md](docs/demo.md)。免費主機閒置 15 分鐘會休眠，第一次打開要等約 1 分鐘；資料每天重置。怎麼部署見 [docs/deploy.md](docs/deploy.md)。

## 快速開始

需要 Docker。

```bash
docker compose up --build
```

約 1 分鐘後打開 <http://localhost:8080>，在登入頁按「以示範角色試用」：

| 帳號 | 角色 | 綁定的業務線節點 | 看得到什麼 |
| --- | --- | --- | --- |
| `admin` | 管理員 | 青石網路（公司） | 全部，含未歸屬；可以管機房、機櫃 |
| `ops` | 維運 | 支付 | 只有支付底下的資源；可以上架、指派自己業務線的設備 |
| `viewer` | 唯讀稽核 | 青石網路（公司） | 全部，但不能改 |

三個帳號的密碼都是 `xcmdb-demo`（只給本機示範用，可用 `DEMO_PASSWORD` 改）。

API 文件（Swagger）：<http://localhost:8080/api/docs>

### 試試採集（第二期）

`docker compose up` 也會起四個模擬器，全部免費、不用任何雲端帳號：

| 模擬什麼 | 用什麼 | 採集程式 |
| --- | --- | --- |
| vCenter | [vcsim](https://github.com/vmware/govmomi/tree/main/vcsim)（VMware 官方） | pyvmomi |
| iDRAC | [Redfish Mockup Server](https://github.com/DMTF/Redfish-Mockup-Server)（DMTF 官方） | Redfish REST |
| AWS | [moto](https://github.com/getmoto/moto) server | boto3 |
| 阿里雲 | `backend/apps/collect/sim/aliyun_server.py`（沒有現成模擬器，自己寫的） | 阿里雲官方 Python SDK |

1. 用 `admin` 登入 → 左邊「採集任務」→ 每個來源按「立即採集」。帶 `business` / `service` / `env` 標籤的資源會自動歸到對應業務線，沒標籤的進「未歸屬」。
2. 讓模擬環境變化：`docker compose exec worker python manage.py sim_drift`（AWS 刪一台、開一台，vCenter 關一台 VM，阿里雲釋放一台、停一台）。
3. 再按一次「立即採集」→「變更紀錄」看到消失、新增（附自動歸屬的理由）、欄位前後差異；「雲資源」同一份清單看 AWS 和阿里雲。

### 試試申請 VM（第三期）

1. 先照上面採集一次 vCenter（vcsim），讓它的叢集進到 CMDB。
2. 用 `ops` 登入 →「VM 申請」→「申請 VM」，叢集選 `模擬 vCenter（vcsim） / DC0_C0`，送出。
3. 換 `admin` 登入 →「審批」→ 核准。幾秒後申請變「完成」：worker 真的在 vcsim 建了 VM，掛在「支付 / 支付 API / prod」。
4. 「稽核時間軸」搜尋 VM 名稱，看到誰在什麼時候送出、核准，以及採集變更。「權限管理」可以建自訂角色、授權、看某人的有效權限；右上「API Token」給腳本用。

### 試試配置下發（第四期）

compose 會開 5 台裝 sshd 的假主機（支付 API 的 prod 3 台、staging 2 台），Ansible 真的用 SSH 對它們下發。

1. 用 `ops` 登入 →「配置下發」→「模板」→ nginx 站台設定「下發」，目標選「支付 API / staging」、dry-run：每台看到要寫入的差異（`client_max_body_size 20m` 來自支付線的變數覆蓋）。
2. 在任務上按「轉成正式下發」；再下發一次，每台都是「沒有變更」。
3. 目標換成整個「支付 API」正式下發：含 prod，會等審批 → `admin` 在「審批」核准。想看失敗：`docker compose stop fakehost-3` 再下發，那台「連不上」，開回來後按「重跑失敗的主機」。
4. 選舊版本「用這版重跑」就是回滾；`docker compose exec fakehost-4 cat /etc/nginx/http.d/xcmdb-app.conf` 看主機上的檔案。

### 試試納管、負載、拓樸（第五期）

40 台主機裝了 agent：5 台假主機容器裡跑真的 `xcmdb-agent`（[agent/](agent/)），33 台由 `agent-sim` 送模擬回報，2 台刻意失聯。

1. 用 `ops` 登入 → 儀表板的「納管狀態」：已納管、失聯、未納管各幾台（只算主機）。點「失聯」看是哪台。
2. 「資源清單」搜尋 `pay-api-prod-web-01` → 詳情「負載與進程 →」：CPU、記憶體、load、網路曲線，前 20 個進程、監聽埠（都是容器裡真的 agent 回報的）。
3. `docker compose stop fakehost-5` 等 5 分鐘：pay-api-staging-web-02 變「失聯」；`docker compose start fakehost-5` 就回來。
4. 「拓樸圖」：業務線視圖從「支付」看到用到的 VM、實體機、雲主機，再到 ESXi、機櫃、Region；網路視圖裡別條線的交換器只顯示「範圍外的設備」。點主機開它的負載頁。
5. 沒裝 agent 的支付主機：主機頁「註冊 Agent」拿到金鑰（只顯示一次），在自己電腦 `pipx install ./agent` 後照畫面上的設定跑 `xcmdb-agent`。

重建資料：`docker compose down -v && docker compose up --build`

Django admin（`/admin/`）需要另外建超級使用者：`docker compose exec backend python manage.py createsuperuser`。示範帳號不是超級使用者，才看得出權限範圍。

## 架構

```
瀏覽器 ──► nginx (:8080) ──┬─► /           Vue SPA（frontend/dist）
                           └─► /api /admin  Django + DRF (gunicorn) ──► PostgreSQL 17
                                                │ 立即採集 / 排程                ▲
                                                ▼                               │ 對帳（單一交易）
                                    Redis ──► Celery worker ──► Collector ──► Snapshot
                                    beat（排程）  reaper（回收中斷的任務）    │
                                                       vcsim · Redfish · moto · 模擬阿里雲
```

- **同一個網域**：nginx 把 `/api` 代理到 Django，其他給 SPA；沒有 CORS，refresh token 的 httpOnly cookie 自然送得到。開發時 Vite proxy 做同一件事。
- **登入**：JWT。access token 只放記憶體（15 分鐘），refresh token 是 httpOnly、`SameSite=Strict`、限定 `/api/v1/auth/` 路徑的 cookie，每次換新並把舊的列入黑名單。simplejwt 只在 `backend/apps/accounts/auth.py` 出現。
- **採集**：每種來源一個 Collector，只負責讀上游、回傳一份 `Snapshot`（純資料）；對帳引擎比對 CMDB，只寫差異成「變更紀錄」。同一份 Snapshot 跑兩次不會有任何變更。見 [ADR 0005](docs/adr/0005-collector-snapshot-reconcile.md)。
- **任務中心**：狀態存在 `Job` 表，Celery 訊息只帶 job id；失敗重試 3 次並記下每次原因，設定錯誤第一次就停；worker 被殺掉，獨立的 reaper 會把任務重新排隊。見 [ADR 0006](docs/adr/0006-job-state-in-the-database.md)。
- **公開 demo**：同一份程式碼包成一個容器（`deploy/demo/Dockerfile`）跑在免費主機：gunicorn 同時送 API 和 SPA，旁邊一個 Celery worker；vCenter、iDRAC、AWS、阿里雲改成重播本機模擬器錄下來的回應，配置主機和 agent 由 worker 模擬，每天重置。見 [ADR 0011](docs/adr/0011-public-demo-one-container.md)。

```mermaid
flowchart LR
  subgraph local["本機 docker compose（17 個容器）"]
    N[nginx] --> D[Django + DRF]
    D --> P[(PostgreSQL)]
    D --> R[(Redis)] --> W[Celery worker / beat / reaper]
    W --> S["vcsim · Redfish · moto · 模擬阿里雲"]
    W --> F["5 台 SSH 假主機（Ansible、真的 agent）"]
  end
  subgraph demo["公開 demo（Render 免費版，一個容器）"]
    G["gunicorn：API + SPA"] --> NP[(Neon Postgres)]
    G --> KV[(Render Key Value)] --> CW["Celery worker + beat"]
    CW --> RS["錄好的模擬器快照"]
    CW --> SA["模擬 agent、模擬配置主機"]
  end
```

- **錯誤格式**：RFC 9457 problem details（`{type, title, status, detail, errors?}`），見 [docs/api-conventions.md](docs/api-conventions.md)。

### 核心模型

```
業務線樹   公司 → 業務線 → 服務 → 環境            （物化路徑 /1/12/13/14/，一次查整棵子樹）

機房鏈     機房 → 機櫃（U 位）→ 實體設備 → ESXi（對應一台實體機）→ VM
                                         vCenter → 叢集 → ESXi
雲端鏈     雲帳號（AWS、阿里雲）→ Region → VPC → 雲主機、雲資料庫

統一資源索引  Resource：實體設備、VM、雲主機、雲資料庫的共同欄位
              （類型、來源、名稱、IP、狀態、納管狀態、業務線節點、負責人）
```

`Resource` 是多表繼承的父表：清單、搜尋、權限都只查這一張表，各類型的細節在自己的表。設計取捨見 [docs/adr](docs/adr)。

### 權限：RBAC × 業務線

- **Permission**：權限碼，例如 `resource.view`、`resource.change`、`idc.change`（清單在 `backend/apps/rbac/registry.py`）。
- **Role**：一組權限碼；內建 `admin`、`ops`、`viewer`。
- **RoleBinding**：使用者或群組 × 角色 × 業務線節點。綁在「支付」就涵蓋支付底下所有服務和環境；綁在公司節點才看得到「未歸屬」的資源。
- 後端每個 ViewSet 都繼承 `ScopedViewSetMixin`：清單和詳情依可見範圍過濾（範圍外是 404），寫入再檢查物件本身和「要指派過去的節點」。授權時也不能給出自己沒有的權限。
- 前端從 `/api/v1/me/permissions` 拿權限碼和範圍，控制選單、按鈕和可選的節點；後端一律再檢查。

## 開發

需要 Python 3.13 + [uv](https://docs.astral.sh/uv/)、Node 22.18 以上 + pnpm，選用 [just](https://just.systems/)。

```bash
docker compose up -d db                  # 只開資料庫（或自備 PostgreSQL）
cd backend && cp .env.example .env       # 本機用的假值
uv sync && uv run python manage.py migrate && uv run python manage.py seed_demo
uv run python manage.py runserver        # http://localhost:8000/api/docs

cd frontend && pnpm install && pnpm dev  # http://localhost:5173，/api 代理到 8000
```

compose 的資料庫開在本機 `127.0.0.1:5433`（避開你自己的 PostgreSQL），`.env.example` 已經指向它。

改了 API 之後：

```bash
just api    # 重產 backend/openapi.yaml 和 frontend/src/api/generated
```

測試：

```bash
just test   # 後端 pytest（含每個 ViewSet 的範圍測試、U 位併發測試、schema 是否過期）＋ 前端 vitest、vue-tsc
just e2e    # Playwright，要先 docker compose up
```

## 開發流程：做完要驗收

這個 repo 用改寫自 [pstack](https://github.com/cursor/plugins/tree/main/pstack)（Lauren Tan，MIT）的流程，寫在 [AGENTS.md](AGENTS.md)，Claude Code 和 Cursor 都會讀。重點：

- 每個功能照固定步驟做：說清楚目標 → 先定資料形狀 → 先寫失敗的測試 → 實作 → 對抗審查 → 在真的介面上驗證 → 寫驗收紀錄。
- 「做完」要有證據：`just verify` 會起一套隔離的乾淨環境，跑健康檢查、API 旅程、瀏覽器旅程和資料庫讀回，證據留在 `verify-evidence/`，最後清掉環境。
- 驗收紀錄在 [docs/acceptance/](docs/acceptance/)：[第一期](docs/acceptance/phase-1.md)、[第二期](docs/acceptance/phase-2.md)、[第三期](docs/acceptance/phase-3.md)、[第四期](docs/acceptance/phase-4.md)、[第五期](docs/acceptance/phase-5.md)。
- 要用完整的 pstack 外掛：在 Claude Code 跑 `/plugin marketplace add cursor/plugins`，再 `/plugin install pstack@cursor-plugins`。

## 專案結構

```
backend/
  config/           settings（base / dev / test / prod）、urls
  core/             分頁、RFC 9457 錯誤處理
  apps/accounts/    使用者、登入紀錄、JWT（auth.py）
  apps/demo/        公開 demo：錄好的模擬器快照與重播、模擬 agent、每日重置（只在 DEMO_LITE 啟用）
  apps/org/         業務線樹
  apps/rbac/        權限碼、角色、角色綁定、範圍計算（services.py）、DRF mixin（drf.py）
  apps/inventory/   Resource 統一索引、資源清單 API、seed_demo
  apps/assets/      機房、機櫃、實體設備（U 位排他約束）
  apps/virtualization/  vCenter、叢集、ESXi、VM
  apps/cloud/       雲帳號、Region、VPC、雲主機、雲資料庫
  apps/dashboard/   儀表板
  apps/collect/     採集：來源、任務、變更紀錄、歸屬規則、collectors/、對帳（reconcile.py）、
                    任務（runner.py）、模擬阿里雲（sim/）、sim_seed / sim_drift / reap_jobs 指令
  apps/audit/       稽核紀錄（append-only）與時間軸
  apps/approvals/   通用審批
  apps/provision/   VM 申請狀態機、佈建（vcsim / 模擬）
  apps/configmgmt/  配置下發：模板與版本、變數覆蓋、可下發主機、下發任務；沙盒渲染（rendering.py）、
                    執行器介面與 Ansible／模擬執行器（executors.py）、依業務線產生主機清單（inventory.py）
  apps/agents/      Agent：HMAC 簽章驗證（auth.py）、回報、納管狀態與 7 天負載（services.py）、模擬 agent（sim.py）
  apps/topology/    實體連線（Link）與四種拓樸視圖（graph.py），依範圍過濾
  openapi.yaml      API 契約（CI 會檢查是否過期）
frontend/
  src/api/          axios 實例（token、refresh）＋ Orval 產生的程式碼
  src/stores/       登入者與權限
  src/views/        登入、儀表板、資源清單（業務線樹）、機房與機櫃、機櫃圖、虛擬化、雲資源、採集任務、變更紀錄、
                    VM 申請、審批、配置下發、稽核時間軸、權限管理、API Token、主機詳情、Agent 與納管、拓樸圖
deploy/nginx/       同網域代理設定
agent/              xcmdb-agent（Python 3.12+、httpx、psutil，可 pipx install）
deploy/fakehost/    配置下發與 agent 的假主機（sshd + python3 + nginx + xcmdb-agent）
deploy/demo/        公開 demo 的單一容器（Dockerfile、start.sh）；render.yaml 是 Render Blueprint
scripts/verify.sh   一鍵驗證（launch / doctor / drive / cleanup）
scripts/verify_collect.py  第二期旅程：對模擬器採集、冪等、消失、重試、殺 worker
scripts/verify_flow.py     第三期旅程：VM 申請 → 核准 → vcsim 建機、稽核、Token、角色
scripts/verify_config.py   第四期旅程：dry-run、冪等、審批、關一台主機再重跑、回滾，讀回主機上的檔案
scripts/verify_agent.py    第五期旅程：真 agent 回報、擋重放與過期時間戳、失聯、7 天清理、拓樸範圍
scripts/verify_demo.sh     第六期：公開 demo 映像在 0.1 CPU / 512 MB 上的冷啟動、展示流程、記憶體
.claude/skills/verify-xcmdb/  給 agent 的驗證說明與功能地圖（.cursor/skills 連到同一份）
docs/acceptance/    驗收紀錄
compose.yaml        本機一鍵啟動
```

## 進度

- [x] **第一期：核心模型 + RBAC**：業務線樹、兩條資源鏈、統一資源索引、RBAC × 業務線範圍、JWT 登入、資源清單、機櫃 U 位圖、儀表板、種子資料、Docker、CI
- [x] **第二期：採集與跨雲**：Collector / CloudProvider 介面、vCenter（vcsim）、iDRAC（Redfish）、AWS（moto）、阿里雲（官方 SDK + 自寫模擬器）、對帳引擎與變更紀錄、依標籤和規則自動歸屬、Celery 任務中心（重試、取消、中斷回收、排程）、虛擬化與雲資源頁面
- [x] **第三期：稽核、審批、VM 申請、權限管理介面**：append-only 稽核（資料庫擋修改刪除）與合併時間軸、通用審批（只能決定一次、不能審自己）、VM 申請狀態機與 Celery 佈建（vcsim 真的建機）、自訂角色與授權畫面、有效權限、API Token（有範圍、會過期）、速率限制
- [x] **第四期：配置管理（Ansible 模板下發）**：執行器介面（Ansible via ansible-runner、模擬）、模板是沙盒渲染的資料、版本與回滾、變數依業務線 → 環境 → 主機覆蓋、主機清單從 CMDB 產生、dry-run 逐台差異、prod 走審批、逐台結果與重跑失敗的主機、5 台 SSH 假主機
- [x] **第五期：納管狀態、負載、拓樸圖**：xcmdb-agent（HMAC-SHA256 + 時間戳 + nonce 擋重放）、已納管／失聯／未納管、負載快照與 7 天歷史、主機詳情（曲線、前 20 個進程、監聽埠）、實體連線與四種拓樸視圖（業務線、網路、虛擬化、雲端，Vue Flow + elkjs），範圍外的鄰居遮成「範圍外的設備」
- [ ] **第六期：公開上線**（進行中）：一個容器的公開版（`DEMO_LITE`：重播錄好的模擬器、模擬 agent 與配置主機、每天重置）、Render + Neon 免費方案、結構化日誌、`/api/readyz`、在 0.1 CPU / 512 MB 上驗證的展示流程（`just verify-demo`）；等部署上線

## 授權

尚未指定。
