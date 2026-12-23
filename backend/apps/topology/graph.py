"""Build the four topology views from the CMDB. Every view goes through the caller's scope:

- resources (實體機、VM、雲主機…) only if `resource.view` covers their 業務線 node;
- platform objects (vCenter、叢集、ESXi、機櫃、雲帳號、Region、VPC) are shown, like their own
  list pages show them, except vCenters / cloud accounts a line's own source brought in;
- in the network view, a neighbour outside your scope is a 「範圍外的設備」 placeholder: you see
  that your server has an uplink, not which switch, its name, IP or port.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from django.db import models
from django.db.models import Q

from apps.assets.models import Device, DeviceKind, Rack
from apps.cloud.models import VPC, CloudAccount, CloudDatabase, CloudInstance, CloudRegion
from apps.collect.visibility import line_owned_hidden
from apps.inventory.models import ManagedState, Resource
from apps.org.models import BusinessNode
from apps.rbac import services as rbac
from apps.virtualization.models import Cluster, Hypervisor, VCenter, VirtualMachine

MAX_NODES = 2000


class NodeType(models.TextChoices):
    RESOURCE = "resource", "資源"
    BUSINESS = "business", "業務線節點"
    RACK = "rack", "機櫃"
    VCENTER = "vcenter", "vCenter"
    CLUSTER = "cluster", "叢集"
    HYPERVISOR = "hypervisor", "ESXi"
    CLOUD_ACCOUNT = "cloud_account", "雲帳號"
    REGION = "region", "Region"
    VPC = "vpc", "VPC"
    GROUP = "group", "分組"
    MASKED = "masked", "範圍外"


MASKED_LABEL = "範圍外的設備"
MASKED_PLATFORM = "範圍外的平台"


@dataclass
class Graph:
    view: str
    nodes: dict[str, dict] = field(default_factory=dict)
    edges: dict[str, dict] = field(default_factory=dict)
    truncated: bool = False

    def node(self, nid: str, type_: str, label: str, **extra) -> str:
        if nid not in self.nodes:
            if len(self.nodes) >= MAX_NODES:
                self.truncated = True
                return ""
            self.nodes[nid] = {
                "id": nid,
                "type": type_,
                "label": label,
                "sublabel": extra.get("sublabel") or "",
                "resource_id": extra.get("resource_id"),
                "kind": extra.get("kind"),
                "managed_state": extra.get("managed_state"),
            }
        return nid

    def resource(self, r: Resource, sublabel: str | None = None) -> str:
        return self.node(
            f"res:{r.pk}",
            "resource",
            r.name,
            sublabel=sublabel if sublabel is not None else (r.ip or ""),
            resource_id=r.pk,
            kind=r.kind,
            managed_state=r.managed_state,
        )

    def edge(self, source: str, target: str, label: str = "") -> None:
        if not source or not target or source not in self.nodes or target not in self.nodes:
            return
        eid = f"{source}->{target}"
        self.edges.setdefault(eid, {"id": eid, "source": source, "target": target, "label": label})

    def as_dict(self) -> dict:
        counts = {s: 0 for s in ManagedState.values}
        for n in self.nodes.values():
            if n["managed_state"]:
                counts[n["managed_state"]] += 1
        return {
            "view": self.view,
            "nodes": list(self.nodes.values()),
            "edges": list(self.edges.values()),
            "truncated": self.truncated,
            "managed_counts": counts,
        }


class Builder:
    def __init__(self, user, node: BusinessNode | None = None, idc_id: int | None = None):
        self.user = user
        self.scope = rbac.scope_for(user, "resource.view")
        self.filter_node = node
        self.idc_id = idc_id
        # Platform objects a line's own collect source brought in carry that line's names: hide them.
        self.hidden_vc = set(line_owned_hidden(user, "vcenter"))
        self.hidden_acct = set(line_owned_hidden(user, "cloud_account"))
        self.can_see_racks = rbac.has_any(user, "idc.view")

    # ------------------------------------------------------------------ helpers
    def resources(self, qs):
        qs = qs.filter(self.scope.q("node"))
        if self.filter_node is not None:
            qs = qs.filter(node__path__startswith=self.filter_node.path)
        return qs

    @property
    def narrowed(self) -> bool:
        """Show only what the visible resources hang off (prune empty platform objects)."""
        return self.filter_node is not None or not self.scope.everything

    def rack_node(self, g: Graph, rack: Rack) -> str:
        if not self.can_see_racks:  # the 機櫃 pages need idc.view, so the graph does too
            return g.node(f"rack:{rack.pk}", "rack", "機櫃")
        return g.node(f"rack:{rack.pk}", "rack", f"{rack.idc.name} {rack.name}", sublabel=f"{rack.height}U")

    def hidden_node(self, g: Graph, key: str) -> str:
        return g.node(f"masked:{key}", "masked", MASKED_PLATFORM)

    # ------------------------------------------------------------------ 網路
    def network(self) -> Graph:
        from .models import Link

        g = Graph("network")
        kinds = [DeviceKind.SERVER, DeviceKind.NETWORK, DeviceKind.STORAGE]
        start = self.resources(Device.objects.filter(device_kind__in=kinds))
        if self.idc_id:
            start = start.filter(rack__idc_id=self.idc_id)
        in_scope = set(Device.objects.filter(self.scope.q("node")).values_list("pk", flat=True))
        devices = {d.pk: d for d in Device.objects.filter(pk__in=start)}
        masks: dict[int, str] = {}

        def endpoint(dev_id: int) -> str:
            if dev_id in in_scope:
                d = devices.get(dev_id)
                if d is None:
                    d = devices[dev_id] = Device.objects.get(pk=dev_id)
                return g.resource(d)
            if dev_id not in masks:
                masks[dev_id] = g.node(f"masked:{len(masks) + 1}", "masked", MASKED_LABEL)
            return masks[dev_id]

        for d in list(devices.values()):
            g.resource(d)
        # Every link of the starting devices, then up to three hops *upstream* through switches you
        # may see (ToR → aggregation → core), not back down to other lines' servers.
        # Link convention: A is the upstream side, so every edge points A → B (core → ToR → server).
        frontier, expanded, seen_links = set(devices), set(devices), set()
        for hop in range(4):
            if not frontier:
                break
            nxt: set[int] = set()
            touching = Q(b_id__in=frontier) if hop else Q(a_id__in=frontier) | Q(b_id__in=frontier)
            for link in Link.objects.filter(touching).exclude(pk__in=seen_links):
                seen_links.add(link.pk)
                a_port = link.a_port if link.a_id in in_scope else "?"
                b_port = link.b_port if link.b_id in in_scope else "?"
                g.edge(endpoint(link.a_id), endpoint(link.b_id), f"{a_port} ↔ {b_port}")
                up = devices.get(link.a_id)
                if link.a_id not in expanded and up is not None and up.device_kind == DeviceKind.NETWORK:
                    nxt.add(link.a_id)
            expanded |= nxt
            frontier = nxt
        return g

    # ------------------------------------------------------------------ 虛擬化
    def virtualization(self) -> Graph:
        g = Graph("virtualization")
        hidden = self.hidden_vc
        vms = list(self.resources(VirtualMachine.objects.all()).select_related("hypervisor__cluster"))
        by_hv: dict[int | None, list] = {}
        on_hidden = []
        for vm in vms:
            if vm.hypervisor_id and vm.hypervisor.cluster.vcenter_id in hidden:
                on_hidden.append(vm)  # your VM on another line's vCenter: keep the VM, hide the platform
            else:
                by_hv.setdefault(vm.hypervisor_id, []).append(vm)
        hvs = Hypervisor.objects.exclude(cluster__vcenter__in=hidden).select_related("cluster__vcenter", "device")
        device_ok = set(Device.objects.filter(self.scope.q("node")).values_list("pk", flat=True))
        if self.narrowed:
            # ESXi hosts that run one of your VMs, or whose server is yours (虛擬化平台的維運).
            mine = self.resources(Device.objects.all()).values("pk")
            hvs = hvs.filter(Q(pk__in=[k for k in by_hv if k is not None]) | Q(device__in=mine))
        for hv in hvs.order_by("cluster__vcenter__name", "cluster__name", "name"):
            vc = hv.cluster.vcenter
            vid = g.node(f"vc:{vc.pk}", "vcenter", vc.name, sublabel=vc.version)
            cid = g.node(f"cl:{hv.cluster.pk}", "cluster", hv.cluster.name)
            g.edge(vid, cid)
            dev = hv.device if hv.device_id in device_ok else None
            hid = g.node(
                f"hv:{hv.pk}",
                "hypervisor",
                hv.name,
                sublabel=hv.ip or "",
                resource_id=dev.pk if dev else None,
                managed_state=dev.managed_state if dev else None,
                kind="server" if dev else None,
            )
            g.edge(cid, hid)
            for vm in by_hv.get(hv.pk, []):
                g.edge(hid, g.resource(vm))
        if not self.narrowed:
            for vc in VCenter.objects.exclude(pk__in=hidden):
                g.node(f"vc:{vc.pk}", "vcenter", vc.name, sublabel=vc.version)
            for cl in Cluster.objects.exclude(vcenter__in=hidden).select_related("vcenter"):
                g.edge(
                    g.node(f"vc:{cl.vcenter_id}", "vcenter", cl.vcenter.name), g.node(f"cl:{cl.pk}", "cluster", cl.name)
                )
        if on_hidden:
            mid = self.hidden_node(g, "vcenter")
            for vm in on_hidden:
                g.edge(mid, g.resource(vm))
        loose = by_hv.get(None, [])
        if loose:
            gid = g.node("group:no-esxi", "group", "沒有對應 ESXi 的 VM", sublabel=f"{len(loose)} 台")
            for vm in loose:
                g.edge(gid, g.resource(vm))
        return g

    # ------------------------------------------------------------------ 業務線
    def business(self) -> Graph:
        g = Graph("business")
        tree_scope = rbac.scope_for(self.user, "business.view")
        nodes = BusinessNode.objects.filter(tree_scope.q("")).order_by("depth", "sort", "name")
        if self.filter_node is not None:
            nodes = nodes.filter(path__startswith=self.filter_node.path)
        for n in nodes:
            nid = g.node(f"biz:{n.pk}", "business", n.name, sublabel=n.get_kind_display(), kind=n.kind)
            if n.parent_id is not None:
                g.edge(f"biz:{n.parent_id}", nid)
        qs = self.resources(Resource.objects.all()).select_related(
            "device__rack__idc",
            "virtualmachine__hypervisor__device__rack__idc",
            "virtualmachine__hypervisor__cluster",
            "cloudinstance__region__account",
            "clouddatabase__region__account",
        )
        if self.idc_id:
            qs = qs.filter(
                Q(device__rack__idc_id=self.idc_id) | Q(virtualmachine__hypervisor__device__rack__idc_id=self.idc_id)
            )
        unassigned = None
        for r in qs.order_by("node_id", "kind", "name"):
            rid = g.resource(r)
            if not rid:
                break
            if r.node_id is None:
                unassigned = unassigned or g.node("group:unassigned", "group", "未歸屬")
                g.edge(unassigned, rid)
            else:
                g.edge(f"biz:{r.node_id}", rid)
            self._where(g, r, rid)
        return g

    def _where(self, g: Graph, r: Resource, rid: str) -> None:
        """What a business resource runs on: VM → ESXi → 機櫃, 實體機 → 機櫃, 雲 → Region."""
        if hasattr(r, "virtualmachine") and r.virtualmachine.hypervisor_id:
            hv = r.virtualmachine.hypervisor
            if hv.cluster.vcenter_id in self.hidden_vc:
                g.edge(rid, self.hidden_node(g, "vcenter"))
                return
            hid = g.node(f"hv:{hv.pk}", "hypervisor", hv.name, sublabel=hv.ip or "")
            g.edge(rid, hid)
            if hv.device_id and hv.device.rack_id:
                g.edge(hid, self.rack_node(g, hv.device.rack))
        elif hasattr(r, "device") and r.device.rack_id:
            g.edge(rid, self.rack_node(g, r.device.rack))
        else:
            for attr in ("cloudinstance", "clouddatabase"):
                if hasattr(r, attr):
                    region = getattr(r, attr).region
                    if region.account_id in self.hidden_acct:
                        g.edge(rid, self.hidden_node(g, "cloud"))
                        return
                    label = f"{region.account.get_provider_display()} {region.code}"
                    g.edge(rid, g.node(f"region:{region.pk}", "region", label, sublabel=region.account.name))

    # ------------------------------------------------------------------ 雲端
    def cloud(self) -> Graph:
        g = Graph("cloud")
        hidden = self.hidden_acct
        everything = [
            *self.resources(CloudInstance.objects.all()).select_related("vpc", "region"),
            *self.resources(CloudDatabase.objects.all()).select_related("vpc", "region"),
        ]
        # Your instance in another line's account: keep it, under a placeholder for the account.
        items = [i for i in everything if i.region.account_id not in hidden]
        on_hidden = [i for i in everything if i.region.account_id in hidden]
        used_regions = {i.region_id for i in items}
        used_vpcs = {i.vpc_id for i in items if i.vpc_id}
        regions = CloudRegion.objects.filter(account__in=CloudAccount.objects.exclude(pk__in=hidden)).select_related(
            "account"
        )
        vpcs = VPC.objects.filter(region__in=regions)
        if self.narrowed:
            regions = regions.filter(pk__in=used_regions)
            vpcs = vpcs.filter(pk__in=used_vpcs)
        for region in regions.order_by("account__provider", "account__name", "code"):
            acct = region.account
            aid = g.node(f"acct:{acct.pk}", "cloud_account", f"{acct.get_provider_display()} {acct.name}")
            g.edge(aid, g.node(f"region:{region.pk}", "region", region.code, sublabel=region.name))
        for vpc in vpcs.order_by("vpc_id"):
            g.edge(f"region:{vpc.region_id}", g.node(f"vpc:{vpc.pk}", "vpc", vpc.name or vpc.vpc_id, sublabel=vpc.cidr))
        for item in sorted(items, key=lambda i: i.name):
            rid = g.resource(item)
            g.edge(f"vpc:{item.vpc_id}" if item.vpc_id else f"region:{item.region_id}", rid)
        if on_hidden:
            mid = self.hidden_node(g, "cloud")
            for item in sorted(on_hidden, key=lambda i: i.name):
                g.edge(mid, g.resource(item))
        return g


VIEWS = {
    "network": Builder.network,
    "virtualization": Builder.virtualization,
    "business": Builder.business,
    "cloud": Builder.cloud,
}
