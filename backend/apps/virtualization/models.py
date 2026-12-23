"""機房鏈的虛擬化段：vCenter → 叢集 → 虛擬化主機（ESXi，對應一台實體機）→ VM."""

from django.db import models

from apps.assets.models import Device
from apps.inventory.models import Resource, ResourceKind, Source


class VCenter(models.Model):
    name = models.CharField("名稱", max_length=64, unique=True)
    host = models.CharField("位址", max_length=255)
    version = models.CharField("版本", max_length=32, blank=True)

    class Meta:
        verbose_name = "vCenter"
        verbose_name_plural = "vCenter"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Cluster(models.Model):
    vcenter = models.ForeignKey(VCenter, on_delete=models.CASCADE, related_name="clusters")
    name = models.CharField("叢集", max_length=64)
    external_id = models.CharField("來源端 ID", max_length=64, blank=True, editable=False)

    class Meta:
        verbose_name = "叢集"
        verbose_name_plural = "叢集"
        ordering = ["vcenter__name", "name"]
        constraints = [models.UniqueConstraint(fields=["vcenter", "name"], name="uniq_cluster_per_vcenter")]

    def __str__(self) -> str:
        return f"{self.vcenter.name}/{self.name}"


class Hypervisor(models.Model):
    """A physical server's role as an ESXi host. Not a Resource itself: the server is."""

    cluster = models.ForeignKey(Cluster, on_delete=models.PROTECT, related_name="hypervisors")
    device = models.OneToOneField(
        Device, null=True, blank=True, on_delete=models.SET_NULL, related_name="hypervisor", verbose_name="實體機"
    )
    name = models.CharField("主機名稱", max_length=128, db_index=True)
    external_id = models.CharField("來源端 ID", max_length=64, blank=True, editable=False)
    ip = models.GenericIPAddressField("IP", null=True, blank=True)
    version = models.CharField("ESXi 版本", max_length=32, blank=True)
    cpu_cores = models.PositiveSmallIntegerField("CPU 核心", null=True, blank=True)
    memory_gb = models.PositiveIntegerField("記憶體 (GB)", null=True, blank=True)

    class Meta:
        verbose_name = "虛擬化主機"
        verbose_name_plural = "虛擬化主機"
        ordering = ["name"]
        # Two vCenters may both have an "esxi-01"; names only need to be unique inside a cluster.
        constraints = [models.UniqueConstraint(fields=["cluster", "name"], name="uniq_hypervisor_name_per_cluster")]

    def __str__(self) -> str:
        return self.name


class PowerState(models.TextChoices):
    ON = "on", "開機"
    OFF = "off", "關機"
    SUSPENDED = "suspended", "暫停"


class VirtualMachine(Resource):
    KIND = ResourceKind.VM

    hypervisor = models.ForeignKey(
        Hypervisor, null=True, blank=True, on_delete=models.SET_NULL, related_name="vms", verbose_name="虛擬化主機"
    )
    uuid = models.CharField("UUID", max_length=64, unique=True)
    os = models.CharField("作業系統", max_length=64, blank=True)
    cpu = models.PositiveSmallIntegerField("vCPU", default=1)
    memory_gb = models.PositiveIntegerField("記憶體 (GB)", default=1)
    disk_gb = models.PositiveIntegerField("磁碟 (GB)", default=0)
    power_state = models.CharField("電源", max_length=16, choices=PowerState.choices, default=PowerState.ON)

    class Meta:
        verbose_name = "虛擬機"
        verbose_name_plural = "虛擬機"

    def save(self, *args, **kwargs):
        self.source = Source.VCENTER
        super().save(*args, **kwargs)
