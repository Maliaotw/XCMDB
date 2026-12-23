"""模擬 agent：讀 seed_demo 寫的金鑰檔，替 33 台主機定時送簽章過的回報（走真的 /api/v1/agent/report）.

python manage.py sim_agents --credentials /var/lib/xcmdb/agent-keys/sim.json --interval 60
"""

import json
import random
import time
from pathlib import Path

import requests
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.agents import signing
from apps.agents.sim import SimHost

PATH = "/api/v1/agent/report"


def _hosts(data: dict):
    return [
        (a["key_id"], a["secret"], SimHost(a["key_id"], a["resource"], a.get("mem_gb", 16), a.get("cpus", 8)))
        for a in data["agents"]
    ]


class Command(BaseCommand):
    help = "替示範主機送模擬的 agent 回報（簽章、nonce 和真的 agent 一樣）"

    def add_arguments(self, parser):
        parser.add_argument("--credentials", required=True)
        parser.add_argument("--server", default="", help="預設用金鑰檔裡的 server")
        parser.add_argument("--interval", type=int, default=60)
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--wait", type=int, default=300, help="等金鑰檔出現最多幾秒")

    def _load(self, path: Path, server_override: str):
        mtime = path.stat().st_mtime
        data = json.loads(path.read_text(encoding="utf-8"))
        return (server_override or data["server"]).rstrip("/"), _hosts(data), mtime

    def handle(self, *args, **opts):
        path = Path(opts["credentials"])
        deadline = time.monotonic() + opts["wait"]
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(2)
        if not path.exists():
            self.stderr.write(f"找不到 {path}")
            return
        interval = max(5, opts["interval"])
        server, hosts, loaded_at = self._load(path, opts["server"])
        self.stdout.write(f"模擬 {len(hosts)} 台 agent → {server}，每 {interval} 秒")
        session = requests.Session()
        rounds = 0
        while True:
            ok = failed = 0
            start = time.monotonic()
            for key_id, secret, host in hosts:
                report = host.report(timezone.now(), interval, with_hardware=rounds % 10 == 0)
                body = json.dumps(report, separators=(",", ":")).encode()
                headers = {
                    **signing.sign_headers(key_id, secret, "POST", PATH, body),
                    "Content-Type": "application/json",
                }
                try:
                    resp = session.post(server + PATH, data=body, headers=headers, timeout=10)
                    ok, failed = (ok + 1, failed) if resp.status_code == 200 else (ok, failed + 1)
                except requests.RequestException:
                    failed += 1
                time.sleep(random.uniform(0, 0.05))
            rounds += 1
            self.stdout.write(f"第 {rounds} 輪：成功 {ok}、失敗 {failed}")
            # A new seed writes new keys: pick them up instead of failing until someone restarts us.
            if path.stat().st_mtime != loaded_at:
                server, hosts, loaded_at = self._load(path, opts["server"])
                self.stdout.write(f"金鑰檔換過了，重新載入 {len(hosts)} 台")
            if opts["once"]:
                return
            time.sleep(max(1.0, interval - (time.monotonic() - start)))
