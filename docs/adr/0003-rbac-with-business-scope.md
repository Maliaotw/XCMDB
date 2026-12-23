# 0003 自建 RBAC × 業務線範圍

## 決定

`Permission`（權限碼）、`Role`、`RoleBinding`（使用者或群組 × 角色 × 業務線節點）。範圍計算在 `apps/rbac/services.py`：把使用者所有綁定收斂成「每個權限碼 → 一組節點路徑」，綁在公司節點就是全部（含未歸屬）。DRF 的 `ScopedViewSetMixin` 把範圍轉成 `Q(node__path__startswith=...)` 加在每個 queryset 上。

## 為什麼不用

- **django-guardian**：權限存「每個使用者 × 每筆物件」，資源上千筆就爆量，也不懂業務線樹的繼承。
- **Casbin（RBAC with domains）**：能回答「能不能」，但清單要過濾哪些列還是得自己轉成 SQL；多一套 policy 儲存。

## 規則

- 清單和詳情都用「看」的權限過濾，範圍外回 404，不洩漏存在與否。
- 寫入檢查兩次：物件目前的節點，以及要指派過去的節點。
- 機房、機櫃、vCenter 這類平台層級物件沒有業務線：有權限碼就能看，修改要在公司節點有權限。機櫃圖裡範圍外的設備只顯示「已佔用」。
- 授權時不能給出自己在那個節點沒有的權限碼（防止越權）。
- 測試：`backend/tests/test_scope.py` 對每個 ViewSet 跑範圍測試，新增 ViewSet 要加進清單。
