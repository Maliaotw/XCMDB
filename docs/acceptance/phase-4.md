# 驗收紀錄：第四期（配置管理：模板下發）

- 日期：2026-12-23
- 分支：v2
- 目標：在 CMDB 裡管理配置模板，主機清單依業務線從 CMDB 產生，先 dry-run 看每台的差異，正式環境下發走第三期的審批，Ansible 真的透過 SSH 下發到 5 台假主機，逐台結果可以重跑、舊版本重跑就是回滾。

## 對照規劃文件的驗收標準

| 驗收標準 | 怎麼證明 | 結果 |
| --- | --- | --- |
| 同一份模板下發兩次，第二次所有主機都回報「沒有變更」 | `test_config.py::test_dry_run_shows_diff_and_changes_nothing_then_second_push_reports_no_change`（模擬執行器）、`test_config_ansible.py::test_file_check_apply_and_second_apply_is_unchanged`（真的 Ansible 對 sshd 容器）、`verify_config.py` 第 3 段（整套 compose） | 通過：第二次兩台 staging 都是「沒有變更」，stats changed=0 |
| 沒有 config.push 或不在業務線範圍內的人看不到也點不了下發 | `test_config.py` 的範圍測試、`test_review_phase4.py`、`verify_config.py` 第 1 段、`e2e/config.spec.ts` viewer 那支 | 通過：viewer 看得到模板和任務、沒有「下發」按鈕，API 403；會員線看不到支付的任務（404）、下發到支付回 400（和節點不存在一樣）；只看得到自己線的可下發主機 |
| 一台假主機關掉時，任務顯示該台失敗、其他台成功，可單獨重跑失敗的那台 | `test_config.py::test_one_host_down_fails_alone_and_only_it_is_rerun`、`test_config_ansible.py::test_unreachable_host_is_reported_and_the_other_succeeds`、`verify_config.py` 第 4 段（`docker compose stop fakehost-3`） | 通過：web-03「連不上」、web-01/02「有變更」、任務「部分失敗」；主機開回來後「重跑失敗的主機」只跑 web-03（prod 再審批一次），而且套到主機層的變數覆蓋 |

## 驗了什麼

| 項目 | 怎麼驗 | 結果 | 證據 |
| --- | --- | --- | --- |
| 後端 | `just test`（vcsim、Redfish、假主機容器開著） | 435 個通過；真的 Ansible 的 4 個在有 `FAKEHOST_ENDPOINT` 時跑（本機和 CI 都跑），共 439 | 測試輸出 |
| 前端 | `pnpm vitest run`、`pnpm type-check`、`pnpm ci:lint` | vitest 14 個通過，其餘無錯 | 測試輸出 |
| 乾淨環境 | `scripts/verify.sh` doctor | schema 2.0.0-phase4、種子 598 筆（多 5 台假主機）、可下發主機 5、5 台假主機在跑 | `verify-evidence/p4-final/` |
| 第一到三期 API 旅程 | `verify_api.py`、`verify_collect.py`、`verify_flow.py` | 30 + 58 + 34 項通過（沒有退步） | `api.jsonl`、`collect.jsonl`、`flow.jsonl` |
| 第四期 API 旅程 | `verify_config.py` | 40 項通過：dry-run 不寫檔（主機上讀回確認）、第二次無變更、prod 等審批且申請人和 viewer 不能核准、關一台再重跑、v2 → v1 回滾、系統帳號真的建出來、sshd 設定通過 `sshd -t`、稽核有下發與審批 | `config.jsonl`、`config.log` |
| 瀏覽器旅程 | Playwright 8 支（第四期 2 支） | 全部通過 | `config-viewer.png`、`config-push-dialog.png`、`config-dry-run-diff.png`、`config-awaiting-approval.png`、`config-pushed.png` |
| 資料庫讀回 | `psql` | 逐台結果：dry-run 有變更 12、正式有變更 16、沒有變更 2、部分失敗任務裡連不上 1；稽核 config_run 12、config_done 12 | `db-config-runs.txt`、`db-audit.txt` |
| 遷移 | `makemigrations --check`、`seed_demo --reset`（有任務和審批單時） | 沒有漏掉的遷移；重建種子成功 | `test_misc.py`、`test_review_phase4.py::test_seed_reset_with_runs_still_works` |

## 對抗審查

照 AGENTS.md 開三個獨立審查者，各在自己的 worktree 和資料庫，只回報有執行證明的問題。成立的發現都留成 `backend/tests/test_review_phase4.py` 的回歸測試（在修之前的 commit a50bd67 上跑，14 個失敗；種子重建那個本來就會過，是審查確認過的行為、留作保護；另外 2 個失控模板的測試在舊程式上會卡住數小時，所以沒在舊程式跑）。

| 焦點 | 成立的發現 | 處理 |
| --- | --- | --- |
| 權限範圍 | 業務線的 config.edit 能把自己主機的連線位址改成別條線（或 worker 自己）的 IP，用平台金鑰推過去；送審後再改位址，核准後會推到不同的機器；模板代碼全公司唯一，能試出別條線的模板；preview 沒檢查「業務線模板只能下發到自己線」；只有 approval.decide 的人能核准自己打不開的下發 | 自訂位址只有公司層級能設；worker 開跑前比對建立時的連線快照、檢查位址沒有和其他線重複；代碼改成同一個擁有者內唯一；preview 用和建立同一個檢查；核准配置下發要多一個 config.view |
| 資料完整性 | 建立後被搬到別條線的主機照樣被推；排隊中被搬進 prod 的主機沒審批就被推；心跳執行緒遇到一次資料庫錯誤就停，reaper 會把還在跑的任務判失敗；駁回和取消的任務主機永遠「等待中」；取消和核准同時發生會死結（409 後自行恢復） | worker 逐台重新檢查「還在任務的業務線底下」「進了 prod 就要有審批」；心跳失敗一次只記錄、重連（採集和 VM 佈建的心跳一起修）；駁回、取消的主機標「沒有執行」；取消先鎖審批單，和核准同順序 |
| 執行安全與前端 | dry-run 的差異會把主機上任何 root 可讀的檔案（/etc/shadow、SSH host key）帶進結果；巢狀迴圈或超大字串的模板能卡住 worker 數小時、吃掉記憶體，心跳還一直打；設定檔內容的前後空白被吃掉；系統帳號模板能刪掉 XCMDB 登入用的帳號；主機層變數覆蓋的編輯按鈕判斷太寬（只是畫面） | 模板只能寫到 `CONFIG_DEST_PREFIXES`（API 和 worker 都擋）；每台渲染在 fork 出來的子程序跑，限 5 秒、限記憶體；內容不再 trim；登入帳號受保護；覆蓋多回傳 `scope_node` 給畫面判斷 |

審查確認沒問題的：模板裡的 `lookup('pipe', …)` 原樣寫進檔案、worker 上沒有被執行；系統帳號的值只接受嚴格格式，進到 Ansible 也沒有作用；位址、帳號擋得住 `-oProxyCommand=…` 這類 ssh 參數；私鑰不在任何 model、序列化器、log 裡，只有 worker 唯讀掛載；前端沒有 `v-html`；別條線的任務、主機、變數、模板、審批在清單、詳情、重跑、稽核都看不到，回應和不存在一樣。

## 影響範圍

- 讓這個改動安全的那一個事實：**一次下發能碰到的，只有 worker 開跑當下仍在任務業務線底下、連線方式和審批時一樣的主機上、允許目錄裡、由沙盒渲染出來的檔案**；模板作者不能讓 worker 執行任何東西。
- 怎麼證明的：`test_review_phase4.py`（搬線、搬進 prod、改連線、位址重複、目錄限制、失控模板）、`test_config.py::test_template_cannot_reach_the_worker`、`test_config_ansible.py::test_file_check_apply_and_second_apply_is_unchanged`（內容裡的 `{{ not templated }}` 原樣落地），以及審查者在真的 sshd 容器上的重現（修後不再成立）。

## 沒驗到的

- SaltStack、Nornir 執行器、排程定期下發、配置漂移偵測：規劃上就延後。
- 真的主機：只有假主機容器；接真的機器要打開 `CONFIG_SSH_HOST_KEY_CHECKING` 並提供 known_hosts（假主機每次啟動 host key 都會變）。
- 同一台主機同時被兩個任務下發沒有鎖（以後跑完的為準）；Celery 訊息遺失時任務會停在「排隊中」，和採集、佈建一樣沒有自動補送。
- 任務詳情會顯示每台實際用到的變數，包含公司層級的覆蓋值；變數不要放密碼。
- 沙盒環境沒有 apk/apt，本機的假主機和後端映像是外觀相同的替代品；repo 裡的 `deploy/fakehost/Dockerfile` 和加了 openssh-client 的後端映像由 CI 實際建置和驗證。

## 給人驗收的步驟

照 `.claude/skills/verify-xcmdb/features/config.md`：

1. `docker compose up --build`，用 `ops` 登入 →「配置下發 → 模板 → nginx 站台設定 → 下發」，目標「支付 API / staging」、dry-run：兩台「有變更」，展開看到 `client_max_body_size 20m`。
2. 「轉成正式下發」，再下發一次：每台「沒有變更」。
3. 目標換成「支付 API」正式下發 → 「待核准」→ `admin` 在「審批」核准 → 5 台結果。
4. `docker compose stop fakehost-3` 後再對 prod 下發一次：那台「連不上」→ `docker compose start fakehost-3` →「重跑失敗的主機」。
5. 任務上選 v1「用這版重跑」：`docker compose exec fakehost-4 cat /etc/nginx/http.d/xcmdb-app.conf` 不再有 gzip。
