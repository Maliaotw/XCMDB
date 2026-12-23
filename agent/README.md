# xcmdb-agent

每隔一段時間把主機的負載、前 20 個進程和監聽埠回報給 XCMDB；硬體資訊每 10 分鐘一次。
請求用 HMAC-SHA256 簽章（金鑰 + 時間戳 + nonce），同一個請求重送會被拒絕，時間差超過 5 分鐘也會被拒絕。
不回報進程的命令列參數（常常帶著密碼）。

```bash
pipx install ./agent          # 或：uv tool install ./agent
# 在 XCMDB 主機頁按「註冊 Agent」拿到 key_id 和 secret（只顯示一次），存成 JSON：
echo '{"server": "http://localhost:8080", "key_id": "agt_…", "secret": "…"}' > agent.json
xcmdb-agent --credentials agent.json --interval 60
```

需要 Python 3.12+。依賴：httpx、psutil。
