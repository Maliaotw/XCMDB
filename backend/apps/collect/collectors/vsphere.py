"""vCenter → clusters, ESXi hosts, VMs (pyvmomi). Locally and in CI this talks to vcsim.

Properties are fetched in bulk through the PropertyCollector with explicit leaf paths: one round
trip per object type instead of one per attribute, and it never deserialises whole `runtime` /
`summary` objects (vcsim leaves some enums empty, which pyvmomi 9 refuses to parse).
"""

from __future__ import annotations

import ssl
from urllib.parse import urlparse

from .base import CollectError, Credentials, Item, Progress, Snapshot, no_progress

VM_PATHS = [
    "name",
    "config.instanceUuid",
    "config.uuid",
    "config.template",
    "runtime.powerState",
    "config.hardware.numCPU",
    "config.hardware.memoryMB",
    "guest.ipAddress",
    "config.guestFullName",
    "summary.storage.committed",
    "summary.storage.uncommitted",
    "customValue",
    "runtime.host",
]
HOST_PATHS = [
    "name",
    "parent",
    "summary.hardware.uuid",
    "summary.hardware.numCpuCores",
    "summary.hardware.memorySize",
    "config.product.version",
    "summary.managementServerIp",
]
POWER = {"poweredOn": "on", "poweredOff": "off", "suspended": "suspended"}
GIB = 1024**3


def _host_port(endpoint: str) -> tuple[str, int]:
    url = urlparse(endpoint if "://" in endpoint else f"https://{endpoint}")
    if not url.hostname:
        raise CollectError(f"vCenter 位址格式不對：{endpoint!r}")
    return url.hostname, url.port or 443


class VSphereCollector:
    def __init__(self, source, credentials: Credentials, progress: Progress = no_progress):
        self.source = source
        self.credentials = credentials
        self.progress = progress

    def collect(self) -> Snapshot:
        from pyVim.connect import Disconnect, SmartConnect

        host, port = _host_port(self.source.endpoint)
        ctx = None
        if not self.source.config.get("verify_tls", True):
            ctx = ssl._create_unverified_context()  # vcsim / lab vCenter with a self-signed cert
        try:
            si = SmartConnect(
                host=host,
                port=port,
                user=self.credentials.username,
                pwd=self.credentials.password,
                sslContext=ctx,
                connectionPoolTimeout=int(self.source.config.get("timeout", 30)),
            )
        except Exception as exc:  # pyvmomi raises socket errors, SSL errors and vim faults alike
            raise CollectError(f"連不上 vCenter {host}:{port}：{exc.__class__.__name__}: {exc}") from exc
        try:
            return self._read(si)
        finally:
            Disconnect(si)

    # ------------------------------------------------------------------
    def _fetch(self, content, vim_type, paths):
        from pyVmomi import vmodl

        pc = vmodl.query.PropertyCollector
        view = content.viewManager.CreateContainerView(content.rootFolder, [vim_type], True)
        try:
            spec = pc.FilterSpec(
                objectSet=[
                    pc.ObjectSpec(
                        obj=view,
                        skip=True,
                        selectSet=[pc.TraversalSpec(name="view", path="view", skip=False, type=type(view))],
                    )
                ],
                propSet=[pc.PropertySpec(type=vim_type, pathSet=paths)],
            )
            rows = []
            for obj in content.propertyCollector.RetrieveContents([spec]):
                row = {p.name: p.val for p in obj.propSet}
                row["_moid"] = obj.obj._moId
                rows.append(row)
            return rows
        finally:
            view.Destroy()

    def _read(self, si) -> Snapshot:
        from pyVmomi import vim

        content = si.RetrieveContent()
        about = content.about
        field_names = {f.key: f.name for f in (content.customFieldsManager.field or [])}
        snap = Snapshot(
            meta={
                "instance_uuid": about.instanceUuid,
                "version": about.version,
                "full_name": about.fullName,
            }
        )
        self.progress(20, "讀取叢集")
        compute = self._fetch(content, vim.ComputeResource, ["name"])
        clusters = {c["_moid"]: c for c in self._fetch(content, vim.ClusterComputeResource, ["name"])}
        for moid, row in clusters.items():
            snap.items.append(Item("cluster", moid, {"name": row["name"]}))
        standalone = {c["_moid"] for c in compute} - set(clusters)
        if standalone:
            # Standalone hosts get one synthetic cluster so every host has a parent.
            snap.items.append(Item("cluster", "standalone", {"name": "（單機主機）"}))

        self.progress(40, "讀取 ESXi 主機")
        for h in self._fetch(content, vim.HostSystem, HOST_PATHS):
            parent = h["parent"]._moId if h.get("parent") is not None else ""
            snap.items.append(
                Item(
                    "hypervisor",
                    h["_moid"],
                    {
                        "name": h["name"],
                        "version": h.get("config.product.version") or "",
                        "cpu_cores": h.get("summary.hardware.numCpuCores"),
                        "memory_gb": round((h.get("summary.hardware.memorySize") or 0) / GIB),
                        "hardware_uuid": h.get("summary.hardware.uuid") or "",
                    },
                    parent=parent if parent in clusters else "standalone",
                )
            )

        self.progress(60, "讀取虛擬機")
        for v in self._fetch(content, vim.VirtualMachine, VM_PATHS):
            if v.get("config.template"):
                continue
            uuid = v.get("config.instanceUuid") or v.get("config.uuid")
            if not uuid:
                continue
            tags = {}
            for cv in v.get("customValue") or []:
                name = field_names.get(cv.key)
                if name and getattr(cv, "value", ""):
                    tags[name] = cv.value
            disk_bytes = (v.get("summary.storage.committed") or 0) + (v.get("summary.storage.uncommitted") or 0)
            host = v.get("runtime.host")
            snap.items.append(
                Item(
                    "vm",
                    uuid,
                    {
                        "name": v["name"],
                        "uuid": uuid,
                        "ip": v.get("guest.ipAddress") or None,
                        "os": v.get("config.guestFullName") or "",
                        "cpu": v.get("config.hardware.numCPU") or 1,
                        "memory_gb": max(1, round((v.get("config.hardware.memoryMB") or 0) / 1024)),
                        "disk_gb": round(disk_bytes / GIB),
                        # None = vCenter didn't say (vcsim leaves it empty sometimes): keep what we had
                        "power_state": POWER.get(str(v.get("runtime.powerState"))),
                    },
                    tags=tags,
                    parent=host._moId if host is not None else None,
                )
            )
        return snap
