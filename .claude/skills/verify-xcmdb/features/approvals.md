# VM 申請、審批、稽核、權限管理、API Token（第三期）

ops 送 VM 申請，admin 核准，worker 在 vcsim 建機並掛到申請的業務線；所有寫入留下改不掉的稽核紀錄；管理員在畫面上管角色和授權；腳本用 API Token。

## Sub-features

- `vmr.flow`: ops 申請 VM（預設落在支付 / 支付 API / prod）→ admin 在「審批」核准 → 狀態「完成」、佈建方式「vCenter（本機是 vcsim）」→ ops 在 VM 清單看到它。
- `vmr.once`: 同一張審批單第二次核准回 409；自己送的單不能自己核准（按鈕不出現，API 403）。
- `vmr.adopt`: 建機後再採集一次 vcsim，VM 還是同一筆、還在支付。
- `vmr.reject`: 駁回要寫原因，申請人看得到原因；草稿或待核准可以撤回。
- `audit.timeline`: 「稽核時間軸」搜尋 VM 名稱：新增 → 送出 → 核准 → 佈建完成，加一筆採集變更（業務線 → 支付）。
- `audit.append-only`: `psql` 對 `audit_auditlog` 做 UPDATE 或 DELETE 會被資料庫拒絕（「稽核紀錄只能新增」）。
- `rbac.roles`: admin 新增自訂角色、勾權限碼；內建角色不能改；viewer 看得到但沒有按鈕。
- `rbac.effective`: 「權限管理 → 有效權限」選 ops：vm.request 等權限碼的範圍是「支付」。
- `token`: 右上「API Token」建立 Token（只顯示一次）；用 `Authorization: Token xcmdb_…` 只讀得到擁有者的範圍、只有選的權限碼；撤銷後 401。

## How to get to it (user POV)

左邊選單「VM 申請」「審批」「稽核時間軸」「權限管理」；右上「API Token」。

## Driving it

- API: `scripts/verify_flow.py --base … --evidence … --compose "docker compose -f compose.yaml -p xcmdb-verify"`（`verify.sh drive` 在 verify_collect 之後跑，因為要先採到 vcsim 的叢集）。
- Browser: `frontend/e2e/vm-request.spec.ts`（在 collect.spec 之後執行）。

## Gotchas

- 只有被 vCenter 採集來源採到的叢集（vcsim 的 DC0_C0…）才真的建機；種子資料的 vc-tpe / vc-txg 叢集會走模擬。
- verify 堆疊把 `THROTTLE_*` 調高：旅程一分鐘內登入幾十次。
