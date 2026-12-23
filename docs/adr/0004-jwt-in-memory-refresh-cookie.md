# 0004 JWT：access 放記憶體，refresh 放 httpOnly cookie

## 決定

- `POST /api/v1/auth/login` 回 `{access}`，同時設 `xcmdb_refresh` cookie（httpOnly、SameSite=Strict、path `/api/v1/auth/`、正式環境 Secure）。
- 前端只把 access 放在記憶體；重新整理頁面時呼叫 `/auth/refresh` 換新的。401 時自動 refresh 一次再重送，同時間的多個 401 共用同一次 refresh。
- refresh 每次輪替，舊的列入黑名單；重複使用舊 refresh 會被拒。
- 套件 djangorestframework-simplejwt 只在 `apps/accounts/auth.py` 使用。它最後一版標示支援到 Django 5.2；如果哪天跟不上，換成 PyJWT 或 session 只要改這個檔。

## 為什麼不把 token 放 localStorage

XSS 能直接讀走。cookie 限定路徑後，一般 API 請求不會帶 refresh，CSRF 面也很小（refresh 只換 token，不改資料）。
