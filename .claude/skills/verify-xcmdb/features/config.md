# 配置下發（第四期）

模板（Jinja2 設定檔或系統帳號）→ 依業務線從 CMDB 產生主機清單 → dry-run 看每台差異 → 正式下發（含 prod 要審批）→ 逐台結果；重跑失敗的、用舊版本回滾。主機是 compose 裡 5 台真的 sshd 容器（`fakehost-1..5`），Ansible 真的連上去。

## Sub-features

- `config.scope`: viewer 看得到模板和任務、沒有「下發」按鈕（API 403）；ops 下發到「會員」回 400（像節點不存在）；ops 只看得到支付的 5 台可下發主機。
- `config.dry-run`: 「配置下發 → 模板 → nginx 站台設定 → 下發」，目標「支付 API / staging」、dry-run → 兩台「有變更」，差異裡 `client_max_body_size 20m`（支付線的覆蓋）；主機上檔案還不存在。
- `config.idempotent`: 同一份模板正式下發兩次，第二次每台都是「沒有變更」。
- `config.approval`: 正式下發到含 prod 的節點 → 「待核准」；ops、viewer 不能核准；admin 在「審批」核准後才執行。
- `config.partial`: 停掉一台假主機 → 那台「連不上」、其他「有變更」、任務「部分失敗」→ 主機開回來 →「重跑失敗的主機」只跑那台（prod 一樣要再審批）。
- `config.rollback`: 下發 v2（加 gzip）→ 在任務上選 v1「用這版重跑」→ 主機上 gzip 那行消失，差異顯示 `-    gzip on;`。
- `config.users` / `config.sshd`: 系統使用者模板建出 deploy、monitor；sshd 模板通過 `sshd -t` 才寫入。

## How to get to it (user POV)

左邊選單「配置下發」：分頁「下發任務」「模板」「可下發主機」；審批在「審批」。

## Driving it

- API: `scripts/verify_config.py --base … --evidence … --compose "docker compose -f compose.yaml -p xcmdb-verify"`（讀回主機上的檔案用 `docker compose exec fakehost-N cat …`）。
- Browser: `frontend/e2e/config.spec.ts`（在 verify_config 之後跑，主機上已經有 v1）。

## Gotchas

- 種子順序：`fakehost-1..3` = pay-api-prod-web-01..03，`fakehost-4..5` = pay-api-staging-web-01..02。
- 模板只能寫到 `CONFIG_DEST_PREFIXES`（預設 /etc/nginx/、/etc/ssh/sshd_config.d/、/etc/xcmdb/、/opt/xcmdb/）。
- 沙盒環境（不是 CI）沒有 apk/apt：`/tmp/sb/build.sh` 會用外觀相同的映像代替，CI 用 repo 裡的 Dockerfile。
