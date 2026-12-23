# 0001 統一資源索引用多表繼承

## 背景

清單、搜尋、權限要把實體設備、VM、雲主機、雲資料庫放在同一個畫面、同一種欄位。舊版用 GenericForeignKey 掛資產，兩個 Host 模型重疊，查詢要拼很多表。

## 決定

`inventory.Resource` 是具體的父表，`Device`、`VirtualMachine`、`CloudInstance`、`CloudDatabase` 用 Django 多表繼承。共同欄位（類型、來源、名稱、IP、狀態、納管狀態、業務線節點、負責人、標籤）只存在父表。

## 結果

- 「支付底下所有資源」是單表查詢，`(node, kind)` 有索引；種子資料規模下清單約 40ms。
- 索引不會和各類型表不同步，不需要 service 層同步或 signal。
- 代價：寫入一筆要兩個 INSERT；讀類型細節要 JOIN。第二期的採集是批次 upsert，可以接受。
- 也考慮過「各類型獨立表 + 索引表由 service 層同步」：更彈性，但多一個會壞的地方，第一期不值得。
