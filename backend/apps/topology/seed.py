"""示範資料的實體連線：核心 → 匯聚 → 機櫃頂（ToR）→ 伺服器、儲存. A is always the upstream side."""

from __future__ import annotations

from collections import defaultdict

from apps.assets.models import Device, DeviceKind, Rack

from .models import Link


def seed() -> int:
    switches = Device.objects.filter(device_kind=DeviceKind.NETWORK).order_by("name")
    core = [d for d in switches if d.name.startswith("sw-core")]
    agg = [d for d in switches if d.name.startswith("sw-agg")]
    tor = [d for d in switches if d.name.startswith("sw-tor")]
    if not (core and agg and tor):
        return 0
    ports: dict[int, int] = defaultdict(int)

    def port(dev: Device, prefix: str = "Eth1/") -> str:
        ports[dev.pk] += 1
        return f"{prefix}{ports[dev.pk]}"

    links = []

    def link(up: Device, down: Device, speed: int, down_prefix: str = "Eth1/") -> None:
        links.append(Link(a=up, a_port=port(up), b=down, b_port=port(down, down_prefix), speed_gbps=speed))

    for i, a in enumerate(agg):  # every aggregation switch has two cores (MLAG pair)
        link(core[(2 * i) % len(core)], a, 100)
        link(core[(2 * i + 1) % len(core)], a, 100)
    for i, t in enumerate(tor):  # every ToR has two aggregation uplinks
        link(agg[(2 * i) % len(agg)], t, 100)
        link(agg[(2 * i + 1) % len(agg)], t, 100)
    racks = list(Rack.objects.order_by("pk"))
    tor_of = {rack.pk: tor[i % len(tor)] for i, rack in enumerate(racks)}
    hosts = Device.objects.filter(device_kind__in=[DeviceKind.SERVER, DeviceKind.STORAGE], rack__isnull=False).order_by(
        "rack_id", "u_start"
    )
    for dev in hosts:
        link(tor_of[dev.rack_id], dev, 25, down_prefix="eth")
    Link.objects.bulk_create(links)
    return len(links)
