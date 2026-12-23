# 0002 業務線樹用物化路徑

## 決定

`BusinessNode.path` 存 `/1/12/13/`，子樹查詢是 `path LIKE '/1/12/%'`（Django 在 PostgreSQL 會為它建 `varchar_pattern_ops` 索引）。移動節點時一次 UPDATE 改掉所有子孫的路徑。

## 為什麼不用

- 遞迴 CTE：每次權限過濾都要遞迴，清單的每個請求都付這個成本。
- django-mptt / django-treebeard：多一個依賴，對四層、幾十個節點的樹沒有好處。
- PostgreSQL `ltree`：很合適，但路徑元素要是標籤字元，`LIKE` 已經夠快。

## 限制

層級固定是 公司 → 業務線 → 服務 → 環境（`clean()` 檢查）。路徑長度 255，以四層和 bigint id 來說足夠。
