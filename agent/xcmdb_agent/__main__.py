"""xcmdb-agent：每隔一段時間回報負載、前 20 個進程和監聽埠；硬體資訊每 10 分鐘一次.

    xcmdb-agent --credentials /etc/xcmdb/agent.json            # {"server": ..., "key_id": ..., "secret": ...}
    XCMDB_SERVER=https://cmdb.example XCMDB_KEY_ID=agt_… XCMDB_SECRET=… xcmdb-agent --once

The credentials come from 「註冊 Agent」 on the host page in XCMDB (the secret is shown once).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import socket
import sys
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from . import __version__, signing
from .collect import Collector

REPORT_PATH = "/api/v1/agent/report"
HARDWARE_EVERY = 600
log = logging.getLogger("xcmdb-agent")


@dataclass
class Credentials:
    server: str
    key_id: str
    secret: str


def load_credentials(path: str | None) -> Credentials | None:
    data: dict = {}
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:  # half-written, corrupt or unreadable: treat as missing
            log.warning("金鑰檔讀不了：%s（%s）", path, exc)
            data = {}
        if not isinstance(data, dict):
            log.warning("金鑰檔格式不對：%s", path)
            data = {}
    server = os.environ.get("XCMDB_SERVER") or data.get("server")
    key_id = os.environ.get("XCMDB_KEY_ID") or data.get("key_id")
    secret = os.environ.get("XCMDB_SECRET") or data.get("secret")
    if not (server and key_id and secret):
        return None
    return Credentials(server.rstrip("/"), key_id, secret)


class Agent:
    def __init__(self, creds: Credentials, interval: int, client: httpx.Client | None = None):
        self.creds = creds
        self.interval = interval
        self.collector = Collector()
        self.client = client or httpx.Client(timeout=10)
        self._hardware_at = 0.0

    def build(self) -> dict:
        report = {
            "hostname": socket.gethostname()[:128],
            "agent_version": __version__,
            "interval": self.interval,
            "boot_time": self.collector.boot_time(),
            "load": self.collector.load(),
            "processes": self.collector.processes(),
            "listening": self.collector.listening(),
        }
        if time.monotonic() - self._hardware_at >= HARDWARE_EVERY or not self._hardware_at:
            report["hardware"] = self.collector.hardware()
        return report

    def send(self, report: dict) -> httpx.Response:
        url = self.creds.server + REPORT_PATH
        body = json.dumps(report, separators=(",", ":")).encode()
        path = urlsplit(url).path
        hdrs = signing.headers(self.creds.key_id, self.creds.secret, "POST", path, body)
        resp = self.client.post(url, content=body, headers=hdrs)
        if resp.status_code == 200 and "hardware" in report:
            self._hardware_at = time.monotonic()
        return resp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="xcmdb-agent", description=__doc__.splitlines()[0])
    parser.add_argument("--credentials", default=os.environ.get("XCMDB_CREDENTIALS", "/etc/xcmdb/agent.json"))
    parser.add_argument("--interval", type=int, default=int(os.environ.get("XCMDB_INTERVAL", "60")))
    parser.add_argument("--once", action="store_true", help="回報一次就結束（成功回 0）")
    parser.add_argument(
        "--wait-credentials",
        type=int,
        default=int(os.environ.get("XCMDB_WAIT_CREDENTIALS", "0")),
        help="等金鑰檔出現最多幾秒（容器啟動時用）",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=os.environ.get("XCMDB_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    interval = min(max(args.interval, 5), 3600)

    deadline = time.monotonic() + args.wait_credentials
    creds = load_credentials(args.credentials)
    while creds is None and time.monotonic() < deadline:
        time.sleep(2)
        creds = load_credentials(args.credentials)
    if creds is None:
        log.error("找不到金鑰：%s（或 XCMDB_SERVER / XCMDB_KEY_ID / XCMDB_SECRET）", args.credentials)
        return 2

    agent = Agent(creds, interval)
    time.sleep(1)  # let cpu_percent() measure something
    backoff = 5
    while True:
        try:
            resp = agent.send(agent.build())
            if resp.status_code == 200:
                try:
                    state = resp.json().get("state")
                except (ValueError, AttributeError):
                    state = "?（回應不是 JSON，可能是代理伺服器的頁面）"
                log.info("回報成功：%s", state)
                backoff = 5
                if args.once:
                    return 0
            else:
                log.warning("回報被拒：HTTP %s %s", resp.status_code, resp.text[:200].replace("\n", " "))
                if resp.status_code in (401, 403):
                    # The key may have been rotated: read the file again next time.
                    agent.creds = load_credentials(args.credentials) or agent.creds
                if args.once:
                    return 1
        except httpx.HTTPError as exc:
            log.warning("連不上 XCMDB：%s", exc)
            if args.once:
                return 1
            time.sleep(min(backoff, interval))
            backoff = min(backoff * 2, 300)
            continue
        time.sleep(interval + random.uniform(-0.1, 0.1) * interval)


if __name__ == "__main__":
    sys.exit(main())
