# ADR 0008：配置下發——模板是資料、Ansible 只負責送、主機清單從 CMDB 來

- 狀態：採用（第四期）

## 決定

1. **執行器介面**（`configmgmt/executors.py`）：XCMDB 決定「哪幾台、每台寫什麼」，執行器只負責送過去並回報每台結果。先做 `AnsibleExecutor`（ansible-runner 2.4 → ansible-core 2.22，SSH 用 piped 傳輸，控制端和主機都不需要 sftp/scp），另有 `SimExecutor`（記憶體裡的主機，測試和日後的公開 demo 用）。SaltStack、Nornir 之後實作同一個 `execute(plan, hooks)`。
2. **模板是資料，不是 playbook**：使用者寫的是一份 Jinja2 設定檔（或一份系統帳號清單），XCMDB 在 `jinja2.sandbox.SandboxedEnvironment` 裡逐台渲染，再用 Ansible `copy src=`（不會再套模板）送出。playbook 永遠是 XCMDB 自己產生的兩種之一。
3. **主機清單從 CMDB 產生**：目標是一個業務線節點（加上可選的主機或標籤篩選），底下有登記「可下發主機」（SSH 帳號、埠）的資源就是清單；和清單、權限用同一個子樹查詢。
4. **變數覆蓋**：版本預設值 → 公司 → 業務線 → 服務 → 環境 → 主機，越後面越優先（最上層 key 取代，不深度合併）。建立任務時每台的變數就凍結，審批人看到的就是會用的。
5. **版本不可變**：改模板＝出新版本；用舊版本重跑就是回滾。
6. **正式環境要審批**：目標主機在代碼為 `prod` 的環境（`CONFIG_APPROVAL_ENV_CODES`）底下時，正式下發先開一張第三期的通用審批單；dry-run 永遠不用。審批人要有那個節點的 `approval.decide` 和 `config.view`。
7. **執行時再檢查一次**：worker 開跑前逐台確認：還在任務的業務線底下、移進正式環境的主機有審批、連線方式和建立任務時一樣、位址沒有和其他業務線的主機重複。不符合的那台直接失敗、說明原因。
8. **一把金鑰，不進資料庫**：compose 的 `ssh-key` 服務用 Python 產生 ed25519 金鑰；私鑰只在 worker 唯讀掛載的 volume，公鑰在另一個只給主機掛的 volume。自訂連線位址只有公司層級的 `config.edit` 能設。
9. **worker 中斷不自動重跑**：半數主機可能已經改了，reaper 把任務標成失敗或部分失敗，由人按「重跑失敗的主機」（下發是冪等的）。

## 為什麼

- Ansible 的模板跑在控制端，可以呼叫 `lookup('pipe', …)`、`lookup('file', …)`；讓模板作者直接寫 playbook 或 Ansible 模板，等於讓他在 worker 上執行指令、讀到資料庫帳密。沙盒渲染＋`copy src=` 把能力限縮成「改自己範圍內主機上的允許目錄裡的檔案」。
- 不自己包 Ansible 內部 API（使用者 2019 年的 AnsibleRunner 就是這樣做，Ansible 2.8 之後介面改掉了）：ansible-runner 是官方支援的介面，事件串流直接對應逐台結果。
- 用 CMDB 產生清單，主機搬到別條線或換 IP，下一次下發自動跟著變，不用另外維護 inventory 檔。

## 代價

- 模板只能寫檔案（限 `CONFIG_DEST_PREFIXES` 底下）或管帳號；裝套件、重啟服務要之後加新的「類型」，不能自由寫 task。
- 每台渲染都 fork 一個子程序（限時 5 秒、限記憶體），200 台約多幾百毫秒。
- run detail 會顯示每台實際用到的變數，包含上層節點的覆蓋值；變數不該放密碼（設定檔本來就會寫到主機上）。
- 模擬主機每次啟動 host key 都變，預設不檢查 host key（`CONFIG_SSH_HOST_KEY_CHECKING`）；接真的主機要打開並提供 known_hosts。
- 同一台主機同時被兩個任務下發沒有鎖（結果以後跑完的為準）；Celery 訊息遺失時任務會停在排隊中（和採集、佈建一樣，沒有掃描補送）。
