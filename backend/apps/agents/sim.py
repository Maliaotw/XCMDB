"""模擬 agent：產生看起來像真的負載、進程和監聽埠（日夜週期 + 雜訊），給種子歷史和 sim_agents 用."""

from __future__ import annotations

import math
import random
import zlib
from datetime import datetime

GiB = 2**30

PROFILES = {
    "web": {
        "procs": ["nginx", "nginx", "nginx", "gunicorn", "gunicorn", "node_exporter", "sshd", "systemd", "rsyslogd"],
        "ports": [("tcp", 80, "nginx"), ("tcp", 443, "nginx"), ("tcp", 8000, "gunicorn"), ("tcp", 22, "sshd")],
        "cpu": 25,
        "mem": 45,
    },
    "java": {
        "procs": ["java", "java", "filebeat", "node_exporter", "sshd", "systemd", "chronyd"],
        "ports": [("tcp", 8080, "java"), ("tcp", 9090, "java"), ("tcp", 22, "sshd")],
        "cpu": 40,
        "mem": 70,
    },
    "db": {
        "procs": ["postgres", "postgres", "postgres", "postgres", "pgbouncer", "node_exporter", "sshd", "systemd"],
        "ports": [("tcp", 5432, "postgres"), ("tcp", 6432, "pgbouncer"), ("tcp", 22, "sshd")],
        "cpu": 30,
        "mem": 80,
    },
    "batch": {
        "procs": ["python3", "python3", "celery", "redis-server", "node_exporter", "sshd", "cron"],
        "ports": [("tcp", 6379, "redis-server"), ("tcp", 22, "sshd")],
        "cpu": 55,
        "mem": 60,
    },
}


def profile_for(name: str) -> str:
    n = name.lower()
    if "db" in n or "dwh" in n or "settle" in n:
        return "db"
    if "report" in n or "risk" in n or "reco" in n or "data" in n:
        return "batch"
    if "api" in n or "web" in n or "sso" in n:
        return "web"
    return "java"


class SimHost:
    """Deterministic per host (seeded by its key), so restarts don't make the curves jump."""

    def __init__(self, key: str, name: str, mem_gb: int = 16, cpus: int = 8):
        self.key = key
        self.name = name
        self.profile = profile_for(name)
        self.mem_total = max(2, mem_gb) * GiB
        self.cpus = max(1, cpus)
        self.phase = (zlib.crc32(key.encode()) % 1000) / 1000 * 2 * math.pi

    def _rng(self, t: datetime) -> random.Random:
        return random.Random(f"{self.key}:{int(t.timestamp()) // 60}")

    def load(self, t: datetime) -> dict:
        spec = PROFILES[self.profile]
        rng = self._rng(t)
        day = (t.hour * 60 + t.minute) / 1440 * 2 * math.pi
        wave = 0.5 + 0.5 * math.sin(day - math.pi / 2 + self.phase / 4)  # busy in the afternoon
        cpu = min(99.0, max(1.0, spec["cpu"] * (0.4 + 1.2 * wave) + rng.gauss(0, 4)))
        mem_pct = min(97.0, max(5.0, spec["mem"] + 8 * wave + rng.gauss(0, 2)))
        load1 = max(0.0, cpu / 100 * self.cpus * (0.8 + rng.random() * 0.4))
        net = (2e6 + 40e6 * wave) * (0.7 + rng.random() * 0.6)
        return {
            "cpu_percent": round(cpu, 1),
            "load1": round(load1, 2),
            "load5": round(load1 * 0.9, 2),
            "load15": round(load1 * 0.8, 2),
            "mem_total": self.mem_total,
            "mem_used": int(self.mem_total * mem_pct / 100),
            "mem_percent": round(mem_pct, 1),
            "disk_percent": round(35 + (zlib.crc32(self.name.encode()) % 40) + wave * 2, 1),
            "net_rx_bps": round(net, 0),
            "net_tx_bps": round(net * 0.6, 0),
            "process_count": 80 + zlib.crc32(self.key.encode()) % 120,
        }

    def processes(self, t: datetime) -> list[dict]:
        rng = self._rng(t)
        spec = PROFILES[self.profile]
        rows = []
        for i, name in enumerate(spec["procs"]):
            heavy = i < 3
            rows.append(
                {
                    "pid": 1000 + i * 37 if name != "systemd" else 1,
                    "name": name,
                    "user": "root" if name in ("sshd", "systemd", "cron", "chronyd", "rsyslogd") else "app",
                    "cpu_percent": round((rng.uniform(5, 30) if heavy else rng.uniform(0, 1.5)), 1),
                    "mem_percent": round((rng.uniform(5, 20) if heavy else rng.uniform(0.1, 1)), 2),
                    "rss": int(self.mem_total * (0.08 if heavy else 0.005)),
                }
            )
        rows.sort(key=lambda r: r["cpu_percent"], reverse=True)
        return rows[:20]

    def listening(self) -> list[dict]:
        spec = PROFILES[self.profile]
        return [
            {"proto": proto, "address": "0.0.0.0", "port": port, "pid": 1000 + i * 37, "process": proc}
            for i, (proto, port, proc) in enumerate(spec["ports"])
        ]

    def hardware(self) -> dict:
        return {
            "os": "Linux 6.8.0（模擬）",
            "kernel": "#1 SMP PREEMPT_DYNAMIC",
            "arch": "x86_64",
            "cpu_model": "Intel Xeon Gold 6430（模擬）",
            "cpu_count": self.cpus,
            "mem_total": self.mem_total,
            "disks": [{"mount": "/", "total": 200 * GiB}, {"mount": "/data", "total": 1000 * GiB}],
            "nics": [{"name": "eth0", "mac": "02:00:00:00:00:01", "addresses": []}],
        }

    def report(self, t: datetime, interval: int, with_hardware: bool) -> dict:
        out = {
            "hostname": self.name,
            "agent_version": "2.0.0-sim",
            "interval": interval,
            "load": self.load(t),
            "processes": self.processes(t),
            "listening": self.listening(),
        }
        if with_hardware:
            out["hardware"] = self.hardware()
        return out
