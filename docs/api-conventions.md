# API 慣例

- 前綴 `/api/v1/`，資源名稱用複數、kebab-case，不加結尾斜線：`/api/v1/business-nodes/12`。
- 認證：`Authorization: Bearer <access>`。access 由 `POST /auth/login` 或 `POST /auth/refresh` 取得；refresh 只在 httpOnly cookie 裡。
- 清單一律分頁：`?page=2&page_size=50`（上限 200），回傳 `{count, page, page_size, results}`。小型參考清單（角色、權限碼、使用者）不分頁，回傳陣列。
- 排序：`?ordering=name`、`?ordering=-updated_at`；可排序欄位寫在各 ViewSet 的 `ordering_fields`。
- 篩選：欄位同名參數，多值重複帶 `?kind=vm&kind=server`；`/resources?node=12` 是「節點 12 整棵子樹」。
- 權限：範圍外的資料在清單裡看不到、詳情回 404；有看的權限但沒有改的權限回 403。
- 錯誤：RFC 9457，`Content-Type: application/problem+json`

  ```json
  {"type": "https://xcmdb.dev/problems/validation", "title": "請求內容有誤", "status": 400,
   "detail": "欄位驗證失敗", "errors": {"u_start": ["U1–U2 已被「pay-api-prod-001」使用"]}}
  ```

  | status | 何時 |
  | --- | --- |
  | 400 | 欄位驗證失敗（`errors` 依欄位列出） |
  | 401 | 沒登入或 token 過期 |
  | 403 | 登入了但沒有這個動作的權限 |
  | 404 | 不存在，或不在你的範圍 |
  | 409 | 資料衝突：U 位被搶、刪除仍被引用的資料 |
- `operationId` 用 `<資源>_<動作>`（`resources_list`、`racks_elevation`），Orval 產生的函式名稱照它取。
- 改 API 後跑 `just api`，`openapi.yaml` 和 `frontend/src/api/generated` 一起提交；CI 會重產並比對。
