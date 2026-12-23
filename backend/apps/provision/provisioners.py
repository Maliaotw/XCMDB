"""Who actually builds the VM.

`VSphereProvisioner` talks to the cluster's vCenter through the vCenter 採集來源 that collected
it (locally and in CI that is vcsim). `SimProvisioner` is for clusters no source knows (the seeded
demo vCenters, the public demo): it makes up a stable UUID and never touches anything.

Both are idempotent per request: a retry after a crash finds the VM it made the first time
(by the `xcmdb-request:<id>` note in vSphere, or by the UUID derived from the request id).
"""

from __future__ import annotations

import ssl
import uuid
from dataclasses import dataclass

from apps.collect.collectors import Credentials
from apps.collect.collectors.vsphere import _host_port

from .models import GUEST_IDS

NAMESPACE = uuid.UUID("6f3c1e0a-6b0e-4c55-9d3f-0f1c2a7b9e11")


class ProvisionError(Exception):
    retryable = True


class ProvisionConfigError(ProvisionError):
    """Retrying won't help (cluster gone from vCenter, no datastore, unknown network)."""

    retryable = False


@dataclass(frozen=True)
class Built:
    uuid: str
    host_key: str | None  # source-side id of the ESXi host it landed on (vSphere moid)
    ip: str | None = None


def marker(request) -> str:
    return f"xcmdb-request:{request.pk}"


def has_marker(annotation: str | None, request) -> bool:
    """Exact token: request 29 must not match a VM built for request 292."""
    import re

    return re.search(rf"(?:^|\s){re.escape(marker(request))}(?:\s|$)", annotation or "") is not None


class SimProvisioner:
    def __init__(self, request, progress):
        self.request, self.progress = request, progress

    def build(self) -> Built:
        self.progress("模擬佈建：不連任何 vCenter")
        return Built(uuid=str(uuid.uuid5(NAMESPACE, marker(self.request))), host_key=None)


class VSphereProvisioner:
    def __init__(self, request, progress, source):
        self.request, self.progress, self.source = request, progress, source

    def build(self) -> Built:
        from pyVim.connect import Disconnect, SmartConnect

        host, port = _host_port(self.source.endpoint)
        creds = Credentials.from_env(self.source.credential_env)
        ctx = None if self.source.config.get("verify_tls", True) else ssl._create_unverified_context()
        try:
            si = SmartConnect(
                host=host, port=port, user=creds.username, pwd=creds.password, sslContext=ctx, connectionPoolTimeout=30
            )
        except Exception as exc:
            raise ProvisionError(f"連不上 vCenter {host}:{port}：{exc.__class__.__name__}: {exc}") from exc
        try:
            return self._build(si)
        finally:
            Disconnect(si)

    def _wait(self, task, what: str):
        from pyVim.task import WaitForTask

        try:
            WaitForTask(task)
        except Exception as exc:
            msg = getattr(exc, "msg", None) or str(exc)
            raise ProvisionError(f"{what}失敗：{msg}") from exc
        return task.info.result

    def _find_cluster(self, content):
        from pyVmomi import vim

        moid = self.request.cluster.external_id
        view = content.viewManager.CreateContainerView(content.rootFolder, [vim.ClusterComputeResource], True)
        try:
            for c in view.view:
                if c._moId == moid:
                    return c
        finally:
            view.Destroy()
        raise ProvisionConfigError(f"vCenter 裡找不到叢集「{self.request.cluster.name}」（可能已刪除，請重新採集）")

    @staticmethod
    def _props(content, objs, paths) -> list[dict]:
        """Leaf properties through the PropertyCollector (whole `runtime` objects from vcsim don't parse)."""
        from pyVmomi import vmodl

        pc = vmodl.query.PropertyCollector
        if not objs:
            return []
        spec = pc.FilterSpec(
            objectSet=[pc.ObjectSpec(obj=o, skip=False) for o in objs],
            propSet=[pc.PropertySpec(type=type(objs[0]), pathSet=paths)],
        )
        rows = []
        for item in content.propertyCollector.RetrieveContents([spec]):
            row = {p.name: p.val for p in item.propSet}
            row["_obj"] = item.obj
            rows.append(row)
        return rows

    def _existing(self, content):
        from pyVmomi import vim

        view = content.viewManager.CreateContainerView(content.rootFolder, [vim.VirtualMachine], True)
        try:
            vms = list(view.view)
        finally:
            view.Destroy()
        for row in self._props(content, vms, ["name", "config.annotation"]):
            if row.get("name") == self.request.name and has_marker(row.get("config.annotation"), self.request):
                return row["_obj"]
        return None

    def _build(self, si) -> Built:
        from pyVmomi import vim

        content = si.RetrieveContent()
        req = self.request
        vm = self._existing(content)
        if vm is not None:
            self.progress("vCenter 已有這次申請建的 VM（上次中斷），沿用")
        else:
            cluster = self._find_cluster(content)
            datacenter = cluster
            while datacenter is not None and not isinstance(datacenter, vim.Datacenter):
                datacenter = datacenter.parent
            if datacenter is None or not cluster.datastore:
                raise ProvisionConfigError(f"叢集「{cluster.name}」沒有可用的 datastore")
            datastore = max(cluster.datastore, key=lambda d: d.summary.freeSpace or 0)
            network = next((n for n in cluster.network if n.name == req.network), None)
            if network is None:
                names = "、".join(sorted(n.name for n in cluster.network)) or "（沒有）"
                raise ProvisionConfigError(f"叢集沒有網段「{req.network}」；可用的有：{names}")
            spec = self._spec(datastore, network)
            self.progress(f"在叢集「{cluster.name}」建立 VM（datastore {datastore.name}）")
            vm = self._wait(datacenter.vmFolder.CreateVM_Task(config=spec, pool=cluster.resourcePool), "建立 VM ")
            self.progress("開機")
            self._wait(vm.PowerOnVM_Task(), "開機")
        (row,) = self._props(content, [vm], ["config.instanceUuid", "config.uuid", "runtime.host", "guest.ipAddress"])
        host = row.get("runtime.host")
        found = row.get("config.instanceUuid") or row.get("config.uuid")
        if not found:
            raise ProvisionError("vCenter 沒有回傳新 VM 的 UUID")
        return Built(
            uuid=found, host_key=host._moId if host is not None else None, ip=row.get("guest.ipAddress") or None
        )

    def _spec(self, datastore, network):
        from pyVmomi import vim

        req = self.request
        controller = vim.vm.device.VirtualDeviceSpec(
            operation=vim.vm.device.VirtualDeviceSpec.Operation.add,
            device=vim.vm.device.ParaVirtualSCSIController(key=1000, busNumber=0, sharedBus="noSharing"),
        )
        disk = vim.vm.device.VirtualDeviceSpec(
            operation=vim.vm.device.VirtualDeviceSpec.Operation.add,
            fileOperation=vim.vm.device.VirtualDeviceSpec.FileOperation.create,
            device=vim.vm.device.VirtualDisk(
                key=2000,
                controllerKey=1000,
                unitNumber=0,
                capacityInKB=req.disk_gb * 1024 * 1024,
                backing=vim.vm.device.VirtualDisk.FlatVer2BackingInfo(diskMode="persistent", thinProvisioned=True),
            ),
        )
        nic = vim.vm.device.VirtualDeviceSpec(
            operation=vim.vm.device.VirtualDeviceSpec.Operation.add,
            device=vim.vm.device.VirtualVmxnet3(
                key=4000,
                backing=vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(network=network, deviceName=network.name),
                connectable=vim.vm.device.VirtualDevice.ConnectInfo(startConnected=True, allowGuestControl=True),
            ),
        )
        return vim.vm.ConfigSpec(
            name=req.name,
            numCPUs=req.cpu,
            memoryMB=req.memory_gb * 1024,
            guestId=GUEST_IDS.get(req.os, "otherGuest64"),
            annotation=f"{marker(req)} · 申請人 {req.requester.username}",
            files=vim.vm.FileInfo(vmPathName=f"[{datastore.name}]"),
            deviceChange=[controller, disk, nic],
        )


def provisioner_for(request, progress):
    """vSphere when a vCenter 採集來源 collected this cluster; otherwise the simulator.
    The public demo (DEMO_LITE) has no vCenter to build in, so it always simulates."""
    from django.conf import settings

    from apps.collect.models import CollectSource, SourceKind

    if settings.DEMO_LITE:
        return "sim", SimProvisioner(request, progress), None

    cluster = request.cluster
    source = None
    if cluster.external_id:
        source = CollectSource.objects.filter(
            kind=SourceKind.VCENTER, vcenter_id=cluster.vcenter_id, enabled=True
        ).first()
    if source is not None:
        return "vsphere", VSphereProvisioner(request, progress, source), source
    return "sim", SimProvisioner(request, progress), None
