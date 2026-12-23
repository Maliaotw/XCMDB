# 0004 JWT：access 放記憶體，refresh 放 httpOnly cookie

## 決定

- `POST /api/v1/auth/login` 回 `{access}`，同時設 `xcmdb_refresh` cookie（httpOnly、SameSite=Strict、path `/api/v1/auth/`、正式環境 Secure）。
- 前端只把 access 放在記憶體；重新整理頁面時呼叫 `/auth/refresh` 換新的。401 時自動 refresh 一次再重送，同時間的多個 401 共用同一次 refresh。
- refresh 每次輪替，舊的列入黑名單；重複使用舊 refresh 會被拒。
- 套件 djangorestframework-simplejwt 只在 `apps/accounts/auth.py` 使用。它最後一版標示支援到 Django 5.2；如果哪天跟不上，換成 PyJWT 或 session 只要改這個檔。

## 為什麼不把 token 放 localStorage

XSS 能直接讀走。cookie 限定路徑後，一般 API 請求不會帶 refresh，CSRF 面也很小（refresh 只換 token，不改資料）。

## 補充（第六期）：同一個瀏覽器自己跟自己搶

0.1 CPU 的公開 demo 上，兩個分頁同時換 refresh、或換到一半按重新整理，很常發生：伺服器已經輪替，但新 cookie 沒到瀏覽器，舊的那張再送一次就是「重複使用」。輪替規則不放寬（同一張 refresh 同時送兩次仍然只有一個成功，見 `test_concurrent_refreshes_with_one_token_only_one_wins`），改兩件事：

- 前端用 Web Locks API（`navigator.locks`，鎖名 `xcmdb-auth-refresh`）讓分頁輪流換 token，第二個分頁等第一個換完，送的就是新 cookie。
- 重複使用的 401 不再刪 cookie（`RefreshReused`）：瀏覽器可能已經拿到比較新的那張。壞掉或過期的 cookie 照舊刪掉。

換到一半就離開頁面（例如連按兩次重新整理）還是可能被登出，要重新登入一次。
