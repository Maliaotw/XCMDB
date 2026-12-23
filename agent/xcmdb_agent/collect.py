"""What the agent reports. Uses psutil; never sends command lines (they often hold passwords)."""

from __future__ import annotations

import contextlib
import os
import platform
import socket
import time

import psutil

TOP_N = 20


class Collector:
    def __init__(self):
        self._net = None  # (time, rx, tx) for rates
        psutil.cpu_percent(None)  # prime: the first call always returns 0.0
        for p in psutil.process_iter():
            with contextlib.suppress(psutil.Error):
                p.cpu_percent(None)

    def hardware(self) -> dict:
        disks, devices = [], set()
        for part in psutil.disk_partitions(all=False)[:64]:
            if part.device in devices or len(disks) >= 32:  # bind mounts repeat the same device
                continue
            devices.add(part.device)
            try:
                disks.append({"mount": part.mountpoint[:255], "total": psutil.disk_usage(part.mountpoint).total})
            except OSError:
                continue
        nics = []
        for name, addrs in list(psutil.net_if_addrs().items())[:32]:
            mac = next((a.address for a in addrs if a.family == psutil.AF_LINK), "")
            ips = [a.address[:64] for a in addrs if a.family in (socket.AF_INET, socket.AF_INET6)][:16]
            nics.append({"name": name[:64], "mac": mac[:32], "addresses": ips})
        return {
            "os": f"{platform.system()} {platform.release()}"[:128],
            "kernel": platform.version()[:128],
            "arch": platform.machine()[:32],
            "cpu_model": (platform.processor() or platform.machine())[:128],
            "cpu_count": psutil.cpu_count() or 1,
            "mem_total": psutil.virtual_memory().total,
            "disks": disks,
            "nics": nics,
        }

    def load(self) -> dict:
        vm = psutil.virtual_memory()
        l1, l5, l15 = os.getloadavg()
        try:
            root = psutil.disk_usage("/").percent
        except OSError:
            root = None
        now = time.monotonic()
        io = psutil.net_io_counters()
        rx = tx = None
        if self._net is not None and now > self._net[0]:
            dt = now - self._net[0]
            rx = max(0.0, (io.bytes_recv - self._net[1]) / dt)
            tx = max(0.0, (io.bytes_sent - self._net[2]) / dt)
        self._net = (now, io.bytes_recv, io.bytes_sent)
        return {
            "cpu_percent": min(100.0, psutil.cpu_percent(None)),
            "load1": l1,
            "load5": l5,
            "load15": l15,
            "mem_total": vm.total,
            "mem_used": min(vm.total, vm.total - vm.available),
            "mem_percent": vm.percent,
            "disk_percent": root,
            "net_rx_bps": rx,
            "net_tx_bps": tx,
            "process_count": len(psutil.pids()),
        }

    def processes(self) -> list[dict]:
        rows = []
        for p in psutil.process_iter(["pid", "name", "username", "memory_percent", "memory_info"]):
            try:
                info = p.info
                rows.append(
                    {
                        "pid": info["pid"],
                        "name": (info["name"] or "")[:64],
                        "user": (info["username"] or "")[:64],
                        "cpu_percent": p.cpu_percent(None),
                        "mem_percent": round(info["memory_percent"] or 0.0, 2),
                        "rss": info["memory_info"].rss if info["memory_info"] else 0,
                    }
                )
            except psutil.Error:
                continue
        rows.sort(key=lambda r: (r["cpu_percent"], r["mem_percent"]), reverse=True)
        return rows[:TOP_N]

    def listening(self) -> list[dict]:
        out = []
        try:
            conns = psutil.net_connections(kind="inet")
        except (psutil.AccessDenied, OSError):
            return out
        names: dict[int, str] = {}
        seen = set()
        for c in conns:
            proto = ("tcp" if c.type == socket.SOCK_STREAM else "udp") + ("6" if c.family == socket.AF_INET6 else "")
            if c.type == socket.SOCK_STREAM and c.status != psutil.CONN_LISTEN:
                continue
            if c.type == socket.SOCK_DGRAM and c.raddr:
                continue
            if not c.laddr:
                continue
            key = (proto, c.laddr.ip, c.laddr.port)
            if key in seen:
                continue
            seen.add(key)
            name = ""
            if c.pid:
                if c.pid not in names:
                    try:
                        names[c.pid] = psutil.Process(c.pid).name()[:64]
                    except psutil.Error:
                        names[c.pid] = ""
                name = names[c.pid]
            out.append(
                {"proto": proto, "address": c.laddr.ip[:64], "port": c.laddr.port, "pid": c.pid, "process": name}
            )
        out.sort(key=lambda r: (r["port"], r["proto"]))
        return out[:200]

    @staticmethod
    def boot_time() -> int:
        return int(psutil.boot_time())
