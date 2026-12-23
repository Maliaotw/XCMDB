"""iDRAC / any BMC speaking Redfish → physical servers. Locally and in CI: DMTF Redfish Mockup Server.

Matches servers by serial number, so a server already entered by hand (with the same 序號) is
adopted instead of duplicated.
"""

from __future__ import annotations

import requests

from .base import CollectError, Credentials, Item, Progress, Snapshot, no_progress


class RedfishCollector:
    def __init__(self, source, credentials: Credentials, progress: Progress = no_progress):
        self.source = source
        self.credentials = credentials
        self.progress = progress
        self.base = source.endpoint.rstrip("/")
        if "://" not in self.base:
            self.base = f"https://{self.base}"
        self.http = requests.Session()
        self.http.verify = bool(source.config.get("verify_tls", True))
        if credentials.username:
            self.http.auth = (credentials.username, credentials.password)
        self.timeout = float(source.config.get("timeout", 15))

    def _get(self, path: str) -> dict:
        from urllib.parse import urlparse

        # Only follow links on the BMC itself: the session carries its Basic-auth credentials.
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            if not (isinstance(path, str) and urlparse(path).netloc == urlparse(self.base).netloc and "@" not in path):
                raise CollectError("Redfish 回應裡有指到別台主機的連結，為了不把帳密送出去，停止採集")
            url = path
        else:
            url = f"{self.base}{path}"
        try:
            res = self.http.get(url, timeout=self.timeout)
        except requests.RequestException as exc:
            raise CollectError(f"連不上 Redfish {self.base}：{exc.__class__.__name__}") from exc
        if res.status_code in (401, 403):
            raise CollectError(f"Redfish 拒絕登入（HTTP {res.status_code}）")
        if res.status_code != 200:
            raise CollectError(f"Redfish {path} 回應 HTTP {res.status_code}")
        try:
            return res.json()
        except ValueError as exc:
            raise CollectError(f"Redfish {path} 不是 JSON") from exc

    def collect(self) -> Snapshot:
        root = self._get("/redfish/v1/")
        snap = Snapshot(meta={"redfish_version": root.get("RedfishVersion", ""), "uuid": root.get("UUID", "")})
        systems = self._get(root.get("Systems", {}).get("@odata.id", "/redfish/v1/Systems"))
        members = systems.get("Members", [])
        for i, m in enumerate(members):
            self.progress(20 + 60 * i // max(len(members), 1), "讀取伺服器")
            s = self._get(m["@odata.id"])
            sn = s.get("SerialNumber") or s.get("SKU") or s.get("Id")
            if not sn:
                continue
            cpu = s.get("ProcessorSummary") or {}
            mem = s.get("MemorySummary") or {}
            snap.items.append(
                Item(
                    "server",
                    str(sn),
                    {
                        "name": s.get("HostName") or s.get("Id") or str(sn),
                        "sn": str(sn),
                        "manufacturer": s.get("Manufacturer") or "",
                        "model": s.get("Model") or "",
                        "cpu_cores": cpu.get("CoreCount") or cpu.get("Count"),
                        "memory_gb": round(mem["TotalSystemMemoryGiB"]) if mem.get("TotalSystemMemoryGiB") else None,
                        "power": (s.get("PowerState") or "").lower(),
                        "health": (s.get("Status") or {}).get("Health") or "",
                    },
                )
            )
        return snap
