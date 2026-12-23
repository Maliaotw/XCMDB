"""對帳引擎：Snapshot vs CMDB → created / updated / gone / restored, written as ChangeRecords.

Rules that make it safe to run any number of times:
- Only fields the source is authoritative for are compared (a VM's 業務線 and 負責人 are CMDB
  data, not vCenter data). Same snapshot twice → the second run writes zero ChangeRecords.
- A resource is matched by (source, external id); if none, an existing row is *adopted* by its
  natural key (VM UUID, server serial number, cloud id within the same account) instead of duplicated.
- "Gone" means "this source reported it before and not now". Rows the source never reported
  (manual entries, seed data, other sources) are never touched.
- A run that suddenly reports nothing for a kind it used to report is refused, so an upstream
  glitch can't mark hundreds of resources as gone.
- Everything happens in one transaction: a failed run leaves the CMDB exactly as it was.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone

from apps.assets.models import Device, DeviceKind
from apps.cloud.models import VPC, CloudAccount, CloudDatabase, CloudInstance, CloudRegion
from apps.inventory.models import Resource, Source
from apps.virtualization.models import Cluster, Hypervisor, PowerState, VCenter, VirtualMachine

from .attribution import Attributor
from .collectors.base import CollectError, ConfigError, Item, Snapshot
from .models import ChangeAction, ChangeRecord, CollectSource, SourceKind

#: Below this many previously-seen rows an empty result is believable (a lab with one VM deleted).
EMPTY_GUARD_MIN = 5


@dataclass(frozen=True)
class Spec:
    model: type[Resource]
    #: fields the source is authoritative for (compared on every run)
    tracked: tuple[str, ...]
    #: fields set only when the row is created (a hand-entered server keeps its own name)
    create_only: tuple[str, ...] = ()


SPECS: dict[str, Spec] = {
    "vm": Spec(VirtualMachine, ("name", "ip", "os", "cpu", "memory_gb", "disk_gb", "power_state", "hypervisor")),
    "cloud_instance": Spec(
        CloudInstance, ("name", "instance_type", "ip", "public_ip", "state", "zone", "region", "vpc")
    ),
    "cloud_database": Spec(
        CloudDatabase, ("name", "engine", "engine_version", "db_class", "endpoint", "region", "vpc")
    ),
    "server": Spec(Device, ("manufacturer", "model", "cpu_cores", "memory_gb", "mgmt_ip"), ("name",)),
}

#: which resource kinds each source kind reports (gone detection only looks at these)
KINDS_BY_SOURCE = {
    SourceKind.VCENTER: ("vm",),
    SourceKind.REDFISH: ("server",),
    SourceKind.AWS: ("cloud_instance", "cloud_database"),
    SourceKind.ALIYUN: ("cloud_instance", "cloud_database"),
}


def _norm(value):
    if value == "":
        return None
    return value


def _display(value) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return ", ".join(f"{k}={v}" for k, v in sorted(value.items())) or None
    return str(value)


class Reconciler:
    def __init__(self, source: CollectSource, job=None):
        self.source = source
        self.job = job
        self.now = timezone.now()
        self.stats = {"created": 0, "updated": 0, "gone": 0, "restored": 0, "unchanged": 0, "assigned": 0}
        self.records: list[ChangeRecord] = []
        self.attributor = Attributor()
        # parents, filled by the structure step: item key → model instance
        self.hypervisors: dict[str, Hypervisor] = {}
        self.regions: dict[str, CloudRegion] = {}
        self.vpcs: dict[tuple[str, str], VPC] = {}

    # ------------------------------------------------------------------------------- entry point
    def apply(self, snap: Snapshot) -> dict[str, int]:
        with transaction.atomic():
            # Serialise runs of the same source even if two workers got the same job somehow.
            CollectSource.objects.select_for_update().get(pk=self.source.pk)
            self._structure(snap)
            for kind in KINDS_BY_SOURCE[self.source.kind]:
                self._resources(kind, snap.of(kind))
            ChangeRecord.objects.bulk_create(self.records)
        return self.stats

    # ------------------------------------------------------------------------------- structure
    def _structure(self, snap: Snapshot) -> None:
        kind = self.source.kind
        if kind == SourceKind.VCENTER:
            self._vcenter(snap)
        elif kind in (SourceKind.AWS, SourceKind.ALIYUN):
            self._cloud_account(snap)

    def _vcenter(self, snap: Snapshot) -> None:
        vc = self.source.vcenter
        if vc is None:
            vc, _ = VCenter.objects.get_or_create(
                name=self.source.name, defaults={"host": self.source.endpoint, "version": snap.meta.get("version", "")}
            )
            CollectSource.objects.filter(pk=self.source.pk).update(vcenter=vc)
            self.source.vcenter = vc
        if vc.version != snap.meta.get("version", vc.version) or vc.host != self.source.endpoint:
            vc.version = snap.meta.get("version", vc.version)
            vc.host = self.source.endpoint
            vc.save(update_fields=["version", "host"])

        clusters: dict[str, Cluster] = {}
        existing = {c.external_id or c.name: c for c in vc.clusters.all()}
        for item in snap.of("cluster"):
            c = existing.get(item.key) or existing.get(item.fields["name"])
            if c is None:
                c = Cluster.objects.create(vcenter=vc, name=item.fields["name"], external_id=item.key)
            elif (c.name, c.external_id) != (item.fields["name"], item.key):
                c.name, c.external_id = item.fields["name"], item.key
                c.save(update_fields=["name", "external_id"])
            clusters[item.key] = c

        by_ext = {h.external_id: h for h in Hypervisor.objects.filter(cluster__vcenter=vc).exclude(external_id="")}
        for item in snap.of("hypervisor"):
            f = item.fields
            cluster = clusters.get(item.parent or "")
            if cluster is None:
                raise CollectError(f"ESXi {f['name']} 的叢集不在這次結果裡")
            h = by_ext.get(item.key) or Hypervisor.objects.filter(name=f["name"]).first()
            values = {
                "name": f["name"],
                "cluster": cluster,
                "version": f.get("version") or "",
                "cpu_cores": f.get("cpu_cores"),
                "memory_gb": f.get("memory_gb"),
                "external_id": item.key,
            }
            if h is None:
                h = Hypervisor.objects.create(**values)
            elif any(getattr(h, k) != v for k, v in values.items()):
                for k, v in values.items():
                    setattr(h, k, v)
                h.save()
            self.hypervisors[item.key] = h

    def _cloud_account(self, snap: Snapshot) -> None:
        provider = self.source.kind  # SourceKind.AWS / ALIYUN share values with cloud.Provider
        account = self.source.cloud_account
        account_id = snap.meta.get("account_id") or self.source.config.get("account_id") or f"source-{self.source.pk}"
        if account is None:
            account, _ = CloudAccount.objects.get_or_create(
                provider=provider, account_id=account_id, defaults={"name": self.source.name}
            )
            owner = CollectSource.objects.filter(cloud_account=account).exclude(pk=self.source.pk).first()
            if owner is not None:
                # One account, one source: otherwise two sources would fight over the same rows and
                # each would mark the other's resources as gone.
                raise ConfigError(f"雲帳號 {account_id} 已經由來源「{owner.name}」採集；一個雲帳號只能設一個來源")
            CollectSource.objects.filter(pk=self.source.pk).update(cloud_account=account)
            self.source.cloud_account = account
        elif account.account_id != account_id:
            raise ConfigError(f"這個來源綁的是帳號 {account.account_id}，這次登入的是 {account_id}；不套用以免混帳")

        regions = {r.code: r for r in account.regions.all()}
        for item in snap.of("region"):
            r = regions.get(item.key)
            if r is None:
                r = CloudRegion.objects.create(account=account, code=item.key, name=item.fields.get("name") or "")
            elif item.fields.get("name") and r.name != item.fields["name"]:
                r.name = item.fields["name"]
                r.save(update_fields=["name"])
            self.regions[item.key] = r
        for item in snap.of("vpc"):
            region = self.regions[item.parent]
            f = item.fields
            vpc, created = VPC.objects.get_or_create(
                region=region, vpc_id=f["vpc_id"], defaults={"name": f.get("name") or "", "cidr": f.get("cidr") or ""}
            )
            if not created and (vpc.name, vpc.cidr) != (f.get("name") or "", f.get("cidr") or ""):
                vpc.name, vpc.cidr = f.get("name") or "", f.get("cidr") or ""
                vpc.save(update_fields=["name", "cidr"])
            self.vpcs[(item.parent, f["vpc_id"])] = vpc

    # ------------------------------------------------------------------------------- resources
    def _desired(self, kind: str, item: Item) -> dict:
        f = item.fields
        if kind == "vm":
            power = f.get("power_state")
            return {
                "name": f["name"],
                "uuid": f["uuid"],
                "ip": _valid_ip(f.get("ip")),
                "os": f.get("os") or "",
                "cpu": f.get("cpu") or 1,
                "memory_gb": f.get("memory_gb") or 1,
                "disk_gb": f.get("disk_gb") or 0,
                "power_state": power if power in PowerState.values else PowerState.OFF,
                "hypervisor": self.hypervisors.get(item.parent or ""),
            }
        if kind in ("cloud_instance", "cloud_database"):
            region = self.regions[item.parent]
            vpc = self.vpcs.get((item.parent, f.get("vpc_id") or ""))
            common = {"name": f["name"], "region": region, "vpc": vpc}
            if kind == "cloud_instance":
                return common | {
                    "instance_id": f["instance_id"],
                    "instance_type": f.get("instance_type") or "",
                    "ip": _valid_ip(f.get("ip")),
                    "public_ip": _valid_ip(f.get("public_ip")),
                    "state": f.get("state") or "",
                    "zone": f.get("zone") or "",
                }
            return common | {
                "db_id": f["db_id"],
                "engine": f.get("engine") or "",
                "engine_version": f.get("engine_version") or "",
                "db_class": f.get("db_class") or "",
                "endpoint": f.get("endpoint") or "",
            }
        # server (Redfish)
        return {
            "name": f["name"],
            "sn": f["sn"],
            "device_kind": DeviceKind.SERVER,
            "manufacturer": f.get("manufacturer") or "",
            "model": f.get("model") or "",
            "cpu_cores": f.get("cpu_cores"),
            "memory_gb": f.get("memory_gb"),
            "mgmt_ip": _valid_ip(
                urlparse(
                    self.source.endpoint if "://" in self.source.endpoint else f"//{self.source.endpoint}"
                ).hostname
            ),
        }

    def _adopt(self, kind: str, model, desired: dict):
        """An existing row this source hasn't claimed yet, found by natural key.

        A row another source already reports is a configuration problem (two vCenters returning the
        same VM UUID, two BMC sources with the same server), never something to silently steal.
        """
        if kind == "vm":
            qs = model.objects.filter(uuid=desired["uuid"])
        elif kind == "server":
            qs = model.objects.filter(sn=desired["sn"])
        elif kind == "cloud_instance":
            qs = model.objects.filter(region=desired["region"], instance_id=desired["instance_id"])
        else:
            qs = model.objects.filter(region=desired["region"], db_id=desired["db_id"])
        row = qs.select_related("collected_by").first()
        if row is not None and row.collected_by_id not in (None, self.source.pk):
            raise ConfigError(f"「{row.name}」已經由來源「{row.collected_by.name}」採集；同一個資源不能由兩個來源回報")
        return row

    def _resources(self, kind: str, items: list[Item]) -> None:
        spec = SPECS[kind]
        model = spec.model
        existing = {r.external_id: r for r in model.objects.filter(collected_by=self.source).select_related("node")}
        alive_before = sum(1 for r in existing.values() if r.gone_at is None)
        if not items and alive_before >= EMPTY_GUARD_MIN and not self.source.config.get("allow_empty"):
            raise ConfigError(
                f"這次沒有採到任何{model._meta.verbose_name}，上次有 {alive_before} 筆；"
                "為避免把它們全部標成消失，這次不套用（確定是真的清空了，請在來源設定 allow_empty）"
            )
        seen: set[str] = set()
        touched: list[int] = []
        for item in items:
            if item.key in seen:
                continue  # an upstream returning the same object twice must not double-count
            seen.add(item.key)
            desired = self._desired(kind, item)
            obj = existing.get(item.key) or self._adopt(kind, model, desired)
            if obj is None:
                self._create(kind, spec, item, desired)
            else:
                self._update(kind, spec, obj, item, desired)
                touched.append(obj.pk)
        if touched:
            Resource.objects.filter(pk__in=touched).update(last_seen_at=self.now)
        for ext_id, obj in existing.items():
            if ext_id not in seen and obj.gone_at is None:
                Resource.objects.filter(pk=obj.pk).update(gone_at=self.now)
                self._record(obj, kind, ChangeAction.GONE, [])
                self.stats["gone"] += 1

    def _create(self, kind: str, spec: Spec, item: Item, desired: dict) -> None:
        obj = spec.model(**desired, tags=item.tags, collected_by=self.source, external_id=item.key)
        obj.last_seen_at = self.now
        if kind == "server":
            obj.source = Source.IDC
        changes = []
        match = self.attributor.resolve(desired["name"], item.tags)
        if match is not None:
            obj.node = match.node
            changes.append(
                {"field": "node", "label": "業務線", "old": None, "new": match.node.full_name(), "reason": match.reason}
            )
            self.stats["assigned"] += 1
        obj.save()
        self._record(obj, kind, ChangeAction.CREATED, changes)
        self.stats["created"] += 1

    def _update(self, kind: str, spec: Spec, obj: Resource, item: Item, desired: dict) -> None:
        changes = []
        for name in spec.tracked:
            new = desired.get(name)
            old = getattr(obj, name)
            if _norm(old) != _norm(new):
                changes.append(
                    {
                        "field": name,
                        "label": str(spec.model._meta.get_field(name).verbose_name),
                        "old": _display(old),
                        "new": _display(new),
                    }
                )
                setattr(obj, name, new)
        if (obj.tags or {}) != item.tags:
            changes.append({"field": "tags", "label": "標籤", "old": _display(obj.tags), "new": _display(item.tags)})
            obj.tags = item.tags
        if obj.node_id is None:
            match = self.attributor.resolve(desired["name"], item.tags)
            if match is not None:
                obj.node = match.node
                changes.append(
                    {
                        "field": "node",
                        "label": "業務線",
                        "old": None,
                        "new": match.node.full_name(),
                        "reason": match.reason,
                    }
                )
                self.stats["assigned"] += 1
        claimed = obj.collected_by_id != self.source.pk
        restored = obj.gone_at is not None
        if not changes and not claimed and not restored:
            self.stats["unchanged"] += 1
            return
        obj.collected_by = self.source
        obj.external_id = item.key
        obj.gone_at = None
        obj.save()
        if restored:
            self._record(obj, kind, ChangeAction.RESTORED, changes)
            self.stats["restored"] += 1
        elif changes:
            self._record(obj, kind, ChangeAction.UPDATED, changes)
            self.stats["updated"] += 1
        else:
            self.stats["unchanged"] += 1  # adopted with identical values: claimed, nothing changed

    def _record(self, obj: Resource, kind: str, action: str, changes: list) -> None:
        self.records.append(
            ChangeRecord(
                job=self.job,
                source=self.source,
                resource=obj,
                resource_kind=obj.kind or kind,
                resource_name=obj.name,
                action=action,
                changes=changes,
            )
        )


def _valid_ip(value):
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None
