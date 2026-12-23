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
- A source bound to a business line only touches rows inside that line: anything else it would
  adopt is skipped (counted, never named), and what it creates lands inside the line.
- Upstream values are coerced to the column (length, integer, IP) before comparing, so one odd
  object can't fail the whole run and an identical upstream compares equal every time.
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
from .collectors.base import Cancelled, ConfigError, Item, Snapshot, Superseded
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


class _Keep:
    """The upstream didn't say (e.g. an empty power state): leave the stored value alone."""

    def __repr__(self):
        return "KEEP"


KEEP = _Keep()


def _coerce(model, values: dict) -> dict:
    """Fit upstream values to the columns: truncate text, parse integers, drop unparsable ones."""
    from django.core.exceptions import FieldDoesNotExist, ValidationError
    from django.db import models

    out = {}
    for name, value in values.items():
        try:
            field = model._meta.get_field(name)
        except FieldDoesNotExist:
            out[name] = value
            continue
        if value is KEEP or field.is_relation:
            out[name] = value
        elif isinstance(field, models.GenericIPAddressField):
            out[name] = _valid_ip(value)
        elif isinstance(field, models.CharField):
            text = "" if value is None else str(value).strip()
            out[name] = text[: field.max_length]
        elif isinstance(field, models.IntegerField):
            try:
                out[name] = field.to_python(value)
            except ValidationError:
                out[name] = None if field.null else field.get_default()
        else:
            out[name] = value
    return out


def _name(value, fallback: str, max_length: int) -> str:
    text = str(value).strip() if value not in (None, "") else ""
    return (text or fallback)[:max_length]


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


SKIP = object()


def _unique(items: list[Item]) -> list[Item]:
    """First occurrence of each key: an upstream returning an object twice must not double-apply."""
    seen: set[str] = set()
    out = []
    for i in items:
        if i.key not in seen:
            seen.add(i.key)
            out.append(i)
    return out


class Reconciler:
    def __init__(self, source: CollectSource, job=None, snapshot_at=None):
        self.source = source
        self.job = job
        self.now = timezone.now()
        #: when the upstream was read; rows seen after that (a VM 申請 just registered) aren't "gone"
        self.snapshot_at = snapshot_at or self.now
        self.stats = {
            "created": 0,
            "updated": 0,
            "gone": 0,
            "restored": 0,
            "unchanged": 0,
            "assigned": 0,
            "skipped": 0,
        }
        #: a source bound to a business line may only touch rows inside that subtree
        self.scope_node = source.node if source.node_id else None
        self.records: list[ChangeRecord] = []
        self.attributor = Attributor()
        # parents, filled by the structure step: item key → model instance
        self.hypervisors: dict[str, Hypervisor] = {}
        self.regions: dict[str, CloudRegion] = {}
        self.vpcs: dict[tuple[str, str], VPC] = {}

    # ------------------------------------------------------------------------------- entry point
    def apply(self, snap: Snapshot) -> dict[str, int]:
        with transaction.atomic():
            if self.job is not None:
                self._fence()
            # Serialise runs of the same source even if two workers got the same job somehow.
            CollectSource.objects.select_for_update().get(pk=self.source.pk)
            self._structure(snap)
            for kind in KINDS_BY_SOURCE[self.source.kind]:
                self._resources(kind, snap.of(kind))
            ChangeRecord.objects.bulk_create(self.records)
        return self.stats

    def _fence(self) -> None:
        """Write only if this attempt still owns the job, and honour a cancel that came in late."""
        from .models import Job, JobStatus

        row = (
            Job.objects.select_for_update(of=("self",))
            .filter(pk=self.job.pk, status=JobStatus.RUNNING, attempts=self.job.attempts)
            .values_list("cancel_requested", flat=True)
            .first()
        )
        if row is None:
            raise Superseded()
        if row:
            raise Cancelled()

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
            vc = VCenter.objects.filter(name=self.source.name).first()
            if vc is not None:
                claimed = CollectSource.objects.filter(vcenter=vc).exclude(pk=self.source.pk).exists()
                if claimed or self.scope_node is not None:
                    # Never take over a vCenter another source (or the platform) already owns.
                    raise ConfigError(f"已經有名為「{self.source.name}」的 vCenter；請把來源改個名字")
            else:
                vc = VCenter.objects.create(
                    name=self.source.name, host=self.source.endpoint, version=snap.meta.get("version", "")
                )
            CollectSource.objects.filter(pk=self.source.pk).update(vcenter=vc)
            self.source.vcenter = vc
        version = str(snap.meta.get("version", vc.version) or "")[:32]
        if vc.version != version or vc.host != self.source.endpoint:
            vc.version, vc.host = version, self.source.endpoint
            vc.save(update_fields=["version", "host"])

        # Clusters: by external id, then by name among clusters that have none yet (hand-entered).
        clusters: dict[str, Cluster] = {}
        rows = list(vc.clusters.all())
        by_ext = {c.external_id: c for c in rows if c.external_id}
        unclaimed = {c.name: c for c in rows if not c.external_id}
        for item in _unique(snap.of("cluster")):
            name = _name(item.fields.get("name"), item.key, 64)
            c = by_ext.get(item.key) or unclaimed.pop(name, None)
            taken = {x.name for x in vc.clusters.exclude(pk=c.pk if c else None)}
            if name in taken:
                name = f"{name} ({item.key})"[:64]  # same name in two datacenters, or a swap mid-rename
            if c is None:
                c = Cluster.objects.create(vcenter=vc, name=name, external_id=item.key)
            elif (c.name, c.external_id) != (name, item.key):
                c.name, c.external_id = name, item.key
                c.save(update_fields=["name", "external_id"])
            clusters[item.key] = c

        # ESXi hosts: only ever matched inside this vCenter.
        mine = Hypervisor.objects.filter(cluster__vcenter=vc)
        by_ext_h = {h.external_id: h for h in mine.exclude(external_id="")}
        by_name_h = {h.name: h for h in mine.filter(external_id="")}
        for item in _unique(snap.of("hypervisor")):
            f = item.fields
            cluster = clusters.get(item.parent or "")
            if cluster is None:
                self.stats["skipped"] += 1  # host without a cluster in this result: skip it, not the run
                continue
            name = _name(f.get("name"), item.key, 128)
            h = by_ext_h.get(item.key) or by_name_h.pop(name, None)
            values = _coerce(
                Hypervisor,
                {
                    "name": name,
                    "cluster": cluster,
                    "version": f.get("version"),
                    "cpu_cores": f.get("cpu_cores"),
                    "memory_gb": f.get("memory_gb"),
                    "external_id": item.key,
                },
            )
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
            if CollectSource.objects.filter(cloud_account=account).exclude(pk=self.source.pk).exists():
                # One account, one source: otherwise two sources would fight over the same rows and
                # each would mark the other's resources as gone. (The other source isn't named: the
                # person running this one may not be allowed to see it.)
                raise ConfigError(f"雲帳號 {account_id} 已經由另一個來源採集；一個雲帳號只能設一個來源")
            CollectSource.objects.filter(pk=self.source.pk).update(cloud_account=account)
            self.source.cloud_account = account
        elif account.account_id != account_id:
            raise ConfigError(f"這個來源綁的是帳號 {account.account_id}，這次登入的是 {account_id}；不套用以免混帳")

        regions = {r.code: r for r in account.regions.all()}
        for item in _unique(snap.of("region")):
            label = _name(item.fields.get("name"), "", 64)
            r = regions.get(item.key)
            if r is None:
                r = CloudRegion.objects.create(account=account, code=item.key[:32], name=label)
            elif label and r.name != label:
                r.name = label
                r.save(update_fields=["name"])
            self.regions[item.key] = r
        for item in _unique(snap.of("vpc")):
            region = self.regions.get(item.parent or "")
            if region is None:
                self.stats["skipped"] += 1
                continue
            f = _coerce(
                VPC,
                {"vpc_id": item.fields.get("vpc_id"), "name": item.fields.get("name"), "cidr": item.fields.get("cidr")},
            )
            vpc, created = VPC.objects.get_or_create(
                region=region, vpc_id=f["vpc_id"], defaults={"name": f.get("name") or "", "cidr": f.get("cidr") or ""}
            )
            if not created and (vpc.name, vpc.cidr) != (f.get("name") or "", f.get("cidr") or ""):
                vpc.name, vpc.cidr = f.get("name") or "", f.get("cidr") or ""
                vpc.save(update_fields=["name", "cidr"])
            self.vpcs[(item.parent, item.fields.get("vpc_id"))] = vpc

    # ------------------------------------------------------------------------------- resources
    def _desired(self, kind: str, item: Item) -> dict | None:
        """Column values for one item, or None when its parent isn't in this result (skip it)."""
        f = item.fields
        name = _name(f.get("name"), item.key, 128)
        if kind == "vm":
            power = f.get("power_state")
            return {
                "name": name,
                "uuid": f.get("uuid") or item.key,
                "ip": _valid_ip(f.get("ip")),
                "os": f.get("os") or "",
                "cpu": f.get("cpu") or 1,
                "memory_gb": f.get("memory_gb") or 1,
                "disk_gb": f.get("disk_gb") or 0,
                "power_state": power if power in PowerState.values else KEEP,
                "hypervisor": self.hypervisors.get(item.parent or ""),
            }
        if kind in ("cloud_instance", "cloud_database"):
            region = self.regions.get(item.parent or "")
            if region is None:
                return None
            vpc = self.vpcs.get((item.parent, f.get("vpc_id") or ""))
            common = {"name": name, "region": region, "vpc": vpc}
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
            "name": name,
            "sn": f.get("sn") or item.key,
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

    def _in_scope(self, node) -> bool:
        if self.scope_node is None:
            return True
        return node is not None and node.path.startswith(self.scope_node.path)

    def _adopt(self, kind: str, model, desired: dict):
        """An existing row found by natural key: returns it to adopt, None to create, or SKIP.

        A row another source already reports (two vCenters returning the same VM UUID), or a row
        outside this source's business line, is skipped and counted — never taken over, and never
        named in the job (the person running it may not be allowed to see that row).
        """
        if kind == "vm":
            qs = model.objects.filter(uuid=desired["uuid"])
        elif kind == "server":
            qs = model.objects.filter(sn=desired["sn"])
        elif kind == "cloud_instance":
            qs = model.objects.filter(region=desired["region"], instance_id=desired["instance_id"])
        else:
            qs = model.objects.filter(region=desired["region"], db_id=desired["db_id"])
        row = qs.select_related("node").first()
        if row is None:
            return None
        if row.collected_by_id not in (None, self.source.pk) or not self._in_scope(row.node):
            return SKIP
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
        for item in _unique(items):
            seen.add(item.key)
            desired = self._desired(kind, item)
            if desired is None:
                self.stats["skipped"] += 1
                continue
            desired = _coerce(model, desired)
            obj = existing.get(item.key) or self._adopt(kind, model, desired)
            if obj is SKIP:
                self.stats["skipped"] += 1
                continue
            if obj is None:
                self._create(kind, spec, item, desired)
            else:
                self._update(kind, spec, obj, item, desired)
                touched.append(obj.pk)
        if touched:
            Resource.objects.filter(pk__in=touched).update(last_seen_at=self.now)
        for ext_id, obj in existing.items():
            newer = obj.last_seen_at is not None and obj.last_seen_at >= self.snapshot_at
            if ext_id not in seen and obj.gone_at is None and not newer:
                Resource.objects.filter(pk=obj.pk).update(gone_at=self.now)
                self._record(obj, kind, ChangeAction.GONE, [])
                self.stats["gone"] += 1

    def _attribute(self, name: str, tags: dict):
        """(node, reason) for an unassigned resource, kept inside this source's line."""
        match = self.attributor.resolve(name, tags)
        if match is not None and self._in_scope(match.node):
            return match.node, match.reason
        if self.scope_node is not None:
            return self.scope_node, "來源所屬的業務線"
        return None, ""

    def _create(self, kind: str, spec: Spec, item: Item, desired: dict) -> None:
        values = {k: v for k, v in desired.items() if v is not KEEP}
        if kind == "vm" and "power_state" not in values:
            values["power_state"] = PowerState.OFF
        obj = spec.model(**values, tags=item.tags, collected_by=self.source, external_id=item.key[:128])
        obj.last_seen_at = self.now
        if kind == "server":
            obj.source = Source.IDC
        changes = []
        node, reason = self._attribute(values["name"], item.tags)
        if node is not None:
            obj.node = node
            changes.append(
                {
                    "field": "node",
                    "label": "業務線",
                    "node_id": node.pk,
                    "old": None,
                    "new": node.full_name(),
                    "reason": reason,
                }
            )
            self.stats["assigned"] += 1
        obj.save()
        self._record(obj, kind, ChangeAction.CREATED, changes)
        self.stats["created"] += 1

    def _update(self, kind: str, spec: Spec, obj: Resource, item: Item, desired: dict) -> None:
        changes = []
        for name in spec.tracked:
            new = desired.get(name)
            if new is KEEP:
                continue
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
        obj.external_id = item.key[:128]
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
    text = str(value).strip().split("%", 1)[0]  # drop an IPv6 zone (fe80::1%ens192): the column can't keep it
    try:
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None
