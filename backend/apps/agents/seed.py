"""示範資料：40 台主機裝了 agent.

- 5 台是配置下發的假主機容器，跑真的 agent（compose 的 fakehost-*）；
- 33 台由 `manage.py sim_agents`（compose 的 agent-sim）送模擬回報，有 24 小時的歷史曲線；
- 2 台刻意失聯：裝了 agent，但三小時前之後就沒有回報。

Credentials go to AGENT_CREDENTIALS_DIR (a volume only the fake hosts and agent-sim mount);
nothing secret is in the repo, and a new seed makes new keys.
"""

from __future__ import annotations

import json
import os
import random
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from apps.inventory.models import ManagedState, Resource

from . import signing
from .models import Agent, LoadSample
from .sim import SimHost

SIM_COUNT = 33
LOST_COUNT = 2
HISTORY_HOURS = 24
HISTORY_STEP_MINUTES = 5


def _spec(r: Resource) -> tuple[int, int]:
    """(memory GB, CPUs) for the simulated numbers."""
    for attr, mem, cpu in (("device", "memory_gb", "cpu_cores"), ("virtualmachine", "memory_gb", "cpu")):
        sub = getattr(r, attr, None) if hasattr(r, attr) else None
        if sub is not None:
            return getattr(sub, mem) or 16, getattr(sub, cpu) or 8
    return 16, 4


def _pick(rng: random.Random, exclude: set[int]) -> list[Resource]:
    base = Resource.objects.filter(node__isnull=False).exclude(pk__in=exclude).order_by("pk")
    servers = list(base.filter(kind="server").exclude(name__startswith="esxi"))
    vms = list(base.filter(kind="vm"))
    cloud = list(base.filter(kind="cloud_instance"))
    picked = rng.sample(servers, 10) + rng.sample(vms, 17) + rng.sample(cloud, 8)
    pay = [r for r in picked if r.name.startswith("pay-")]
    # The 支付 demo account (ops) should see a few managed hosts and one lost one.
    if len(pay) < 6:
        extra = [r for r in vms if r.name.startswith("pay-") and r not in picked][: 6 - len(pay)]
        picked = extra + picked[len(extra) :]
    return picked


def seed(fake_hosts: list[Resource], rng: random.Random, created_by=None) -> dict:
    now = timezone.now()
    hosts = _pick(rng, {h.pk for h in fake_hosts})
    pay_prod = [r for r in hosts if r.name.startswith("pay-prod")]
    lost = [pay_prod[0] if pay_prod else hosts[0]]
    lost.append(next(r for r in reversed(hosts) if r not in lost and not r.name.startswith("pay-")))
    sim_hosts = [r for r in hosts if r not in lost][:SIM_COUNT]

    creds = {"real": [], "sim": []}

    def make(resource: Resource) -> tuple[Agent, str]:
        key_id, salt = signing.new_key()
        agent = Agent.objects.create(resource=resource, key_id=key_id, salt=salt, created_by=created_by)
        return agent, signing.derive_secret(key_id, salt)

    if settings.DEMO_LITE:
        # The public demo runs no fake-host containers: their agents are simulated like the rest.
        sim_hosts = list(fake_hosts) + sim_hosts
    else:
        for vm in fake_hosts:
            agent, secret = make(vm)
            creds["real"].append({"resource": vm.name, "key_id": agent.key_id, "secret": secret})

    samples = []
    steps = HISTORY_HOURS * 60 // HISTORY_STEP_MINUTES
    for resource in sim_hosts + lost:
        agent, secret = make(resource)
        mem, cpu = _spec(resource)
        host = SimHost(agent.key_id, resource.name, mem_gb=mem, cpus=cpu)
        last = now - timedelta(hours=3) if resource in lost else now - timedelta(seconds=rng.randint(5, 50))
        for i in range(steps, -1, -1):
            t = last - timedelta(minutes=i * HISTORY_STEP_MINUTES)
            load = host.load(t)
            samples.append(LoadSample(agent=agent, at=t, **{k: load[k] for k in _SAMPLE_FIELDS}))
        report = host.report(last, 60, with_hardware=True)
        agent.snapshot = {k: report[k] for k in ("load", "processes", "listening", "hardware")}
        agent.snapshot["reported_at"] = last.isoformat()
        agent.hostname, agent.agent_version, agent.interval = resource.name, report["agent_version"], 60
        agent.last_seen_at, agent.hardware_at = last, last
        agent.save()
        state = ManagedState.LOST if resource in lost else ManagedState.MANAGED
        Resource.objects.filter(pk=resource.pk).update(managed_state=state)
        if resource not in lost:
            creds["sim"].append(
                {"resource": resource.name, "key_id": agent.key_id, "secret": secret, "mem_gb": mem, "cpus": cpu}
            )
    LoadSample.objects.bulk_create(samples, batch_size=2000)
    _write_credentials(creds)
    return {"agents": Agent.objects.count(), "lost": len(lost), "samples": len(samples)}


_SAMPLE_FIELDS = (
    "cpu_percent",
    "load1",
    "load5",
    "load15",
    "mem_percent",
    "mem_used",
    "mem_total",
    "disk_percent",
    "net_rx_bps",
    "net_tx_bps",
    "process_count",
)


def _write_credentials(creds: dict) -> None:
    """One directory per reader, files 0600: each fake host mounts only its own directory (compose
    `volume.subpath`), and only agent-sim sees the simulated hosts' keys."""
    out = settings.AGENT_CREDENTIALS_DIR
    if not out:
        return
    path = Path(out)
    server = os.environ.get("AGENT_SERVER_URL", "http://web")
    for item in creds["real"]:
        _dump(path / "hosts" / item["resource"] / "agent.json", {"server": server, **item})
    _dump(path / "sim" / "sim.json", {"server": os.environ.get("AGENT_SIM_SERVER_URL", server), "agents": creds["sim"]})


def _dump(file: Path, data) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(file.parent, 0o700)
    tmp = file.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(file)  # atomic: a reader never sees half a file


def wipe() -> None:
    Agent.objects.all().delete()
