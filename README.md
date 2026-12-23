# XCMDB

[![ci](https://github.com/Maliaotw/XCMDB/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Maliaotw/XCMDB/actions/workflows/ci.yml)

機房資產管理系統：記錄實體伺服器、虛擬機、網路設備、機房與機櫃，並定期從 vSphere、ESXi、iDRAC 自動採集資源資訊。

- **資產管理**：實體伺服器、網路設備、儲存設備集中管理，可依名稱、類型、狀態、機櫃篩選。
- **機房與機櫃**：機櫃以圖呈現前後兩面，看得到每台設備放在第幾 U；也記錄 ISP 線路接入。
- **自動採集**：用 Celery 定期從 vSphere（Cluster、Host、Instance）與 iDRAC 抓資料，不必手動維護。
- **快速建立虛擬機**：從系統直接建立 VMware 虛擬機。
- **主機回報 agent**：`client/` 裝在主機上，回報 CPU、記憶體、硬碟、網卡資訊。
- **LDAP 登入**：可接公司的 LDAP 帳號。

技術：Django 2.1 + Django REST Framework、Vue 2 + Element UI、Celery + Redis、MySQL／PostgreSQL、OpenResty、Docker Compose。採集用到我自己寫的 [pyvsphere](https://github.com/Maliaotw/pyvsphere) 與 [pyesxi](https://github.com/Maliaotw/pyesxi)。

| 機櫃管理 | 資產列表 |
| --- | --- |
| ![機櫃管理](.readme_images/2020-12-21-16-32-37.png) | ![資產列表](.readme_images/2020-12-21-16-33-57.png) |
| **首頁** | **虛擬機列表** |
| ![首頁](.readme_images/2020-12-21-16-37-14.png) | ![虛擬機列表](.readme_images/2020-12-21-16-36-16.png) |

<details>
<summary>更多截圖：機櫃列表、任務列表、任務詳情、系統設定</summary>

| 機櫃列表 | 任務列表 |
| --- | --- |
| ![機櫃列表](.readme_images/2020-12-21-16-33-40.png) | ![任務列表](.readme_images/2020-12-21-16-34-26.png) |
| **任務詳情** | **系統設定** |
| ![任務詳情](.readme_images/2020-12-21-16-35-08.png) | ![系統設定](.readme_images/2020-12-21-16-35-48.png) |

</details>

---

## 快速開始

需要 Docker 與 Docker Compose。

### 開發環境

```bash
docker network create cmdb
docker-compose -f docker-compose-dev.yml up -d

# 改了 OpenResty 設定後重新載入
docker-compose -f docker-compose-dev.yml exec openresty bash -c "nginx -s reload"
```

開發環境直接讀 `backend/.example.env`，資料庫用 MySQL。

### 正式環境

```bash
cp backend/.example.env backend/.env   # 填入資料庫、Redis、LDAP、vCenter、iDRAC 等設定
docker network create ops
docker-compose up -d
```

正式環境資料庫用 PostgreSQL。容器啟動時會先等資料庫就緒，再執行 migrate、collectstatic、載入初始資料，最後用 Gunicorn 啟動 Django。

<details>
<summary>不用 Docker：手動安裝後端與前端</summary>

**後端**（Python 3.8、MySQL 5.7 或 PostgreSQL、Redis 5）

```bash
# 系統套件（Ubuntu／Debian）
apt-get install -y build-essential libpq-dev gettext gcc ldap-utils libffi-dev libldap2-dev libsasl2-dev
# CentOS／RHEL：yum install -y gcc gcc-c++ python-devel openldap-devel

python -m venv venv && source venv/bin/activate
pip install --upgrade pip
pip install -r backend/requirements.txt
# 套件版本衝突時可以試：pip install --use-deprecated=legacy-resolver -r backend/requirements.txt

cp backend/.example.env backend/.env   # 編輯資料庫與 Redis 連線

cd backend/cmdb
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py loaddata ../files/db.json   # 初始資料
python manage.py runserver 0.0.0.0:8000
```

**前端**（Node.js 10 以上）

```bash
cd frontend
npm install
npm run serve     # http://localhost:9528，API 轉到 VUE_APP_CORE_HOST（預設 http://127.0.0.1:8000）
npm run build     # 產出在 frontend/lina/
```

前端設定在 `frontend/.env.development`：`VUE_APP_BASE_API`、`VUE_APP_PUBLIC_PATH`（預設 `/ui/`）、`VUE_APP_CORE_HOST`。

</details>

---

## 專案結構

```
backend/
  cmdb/              Django 專案
    assets/          資產、機房、機櫃、ISP
    hosts/           主機與硬體資訊
    vm/              vSphere 虛擬機、Cluster、Host
    tasks/           作業中心（任務）
    authentication/  登入、LDAP、API token
    api/             client agent 回報資產的 API
    settings/        系統設定
  files/             初始資料（db.json）
frontend/            Vue 2 + Element UI 後台
client/              主機資產回報 agent（見 client/readme.md）
compose/             Docker 映像（django、openresty）
openresty/           OpenResty 設定
```

## 設定

所有設定都用環境變數，範本在 `backend/.example.env`：

- 資料庫、Redis 連線
- LDAP 登入
- vCenter、iDRAC 帳號（也可以在系統設定頁改）
- API token 與 client 回報用的金鑰：每個部署各自產生一組，不要沿用範本裡的值

client agent 的設定在 `client/conf/settings.py`，回報金鑰 `ASSETKEY` 要和後端一致。

## 狀態

這是 2020 年寫的版本（Django 2.1、Vue 2），依賴版本較舊。
