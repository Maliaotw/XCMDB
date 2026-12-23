"""機房鏈：機房 → 機櫃（U 位）→ 實體設備."""

from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import IntegerRangeField, RangeOperators
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Func, Q

from apps.inventory.models import Resource, ResourceKind, Source


class IDC(models.Model):
    name = models.CharField("機房", max_length=64, unique=True)
    code = models.SlugField("代碼", max_length=32, unique=True)
    address = models.CharField("地址", max_length=255, blank=True)
    contact = models.CharField("聯絡窗口", max_length=64, blank=True)
    remark = models.TextField("備註", blank=True)

    class Meta:
        verbose_name = "機房"
        verbose_name_plural = "機房"
        ordering = ["code"]

    def __str__(self) -> str:
        return self.name


class Rack(models.Model):
    idc = models.ForeignKey(IDC, on_delete=models.PROTECT, related_name="racks", verbose_name="機房")
    name = models.CharField("機櫃", max_length=32)
    height = models.PositiveSmallIntegerField("高度 (U)", default=42)
    max_power_w = models.PositiveIntegerField("最大功率 (W)", default=0)
    remark = models.TextField("備註", blank=True)

    class Meta:
        verbose_name = "機櫃"
        verbose_name_plural = "機櫃"
        ordering = ["idc__code", "name"]
        constraints = [models.UniqueConstraint(fields=["idc", "name"], name="uniq_rack_name_per_idc")]

    def __str__(self) -> str:
        return f"{self.idc.name} {self.name}"


class DeviceKind(models.TextChoices):
    SERVER = ResourceKind.SERVER
    NETWORK = ResourceKind.NETWORK
    STORAGE = ResourceKind.STORAGE
    OTHER = ResourceKind.OTHER


class Int4Range(Func):
    function = "int4range"
    output_field = IntegerRangeField()


class Device(Resource):
    """實體設備（伺服器、網通、儲存、其他）. Kind is chosen per row, not per subclass."""

    device_kind = models.CharField("設備類型", max_length=16, choices=DeviceKind.choices)
    sn = models.CharField("序號", max_length=64, unique=True)
    asset_no = models.CharField("資產編號", max_length=64, blank=True)
    manufacturer = models.CharField("廠牌", max_length=64, blank=True)
    model = models.CharField("型號", max_length=64, blank=True)
    mgmt_ip = models.GenericIPAddressField("管理 IP (iDRAC)", null=True, blank=True)
    cpu_cores = models.PositiveSmallIntegerField("CPU 核心", null=True, blank=True)
    memory_gb = models.PositiveIntegerField("記憶體 (GB)", null=True, blank=True)
    disk_gb = models.PositiveIntegerField("磁碟 (GB)", null=True, blank=True)
    warranty_until = models.DateField("保固到期", null=True, blank=True)
    rack = models.ForeignKey(
        Rack, null=True, blank=True, on_delete=models.PROTECT, related_name="devices", verbose_name="機櫃"
    )
    u_start = models.PositiveSmallIntegerField("起始 U", null=True, blank=True, help_text="由下往上，從 1 開始")
    u_height = models.PositiveSmallIntegerField("高度 (U)", default=1, validators=[MinValueValidator(1)])

    class Meta:
        verbose_name = "實體設備"
        verbose_name_plural = "實體設備"
        constraints = [
            # Two devices can never share a U in the same rack, even under concurrent writes.
            ExclusionConstraint(
                name="rack_u_no_overlap",
                expressions=[
                    (F("rack"), RangeOperators.EQUAL),
                    (Int4Range(F("u_start"), F("u_start") + F("u_height")), RangeOperators.OVERLAPS),
                ],
                condition=Q(rack__isnull=False, u_start__isnull=False),
                violation_error_message="這個 U 位已經有設備",
            ),
            models.CheckConstraint(condition=Q(u_height__gte=1), name="device_u_height_positive"),
            models.CheckConstraint(
                condition=Q(rack__isnull=True) | Q(u_start__isnull=False), name="device_racked_needs_u"
            ),
        ]

    def save(self, *args, **kwargs):
        self.kind = self.device_kind
        if not self.source:
            self.source = Source.IDC
        super().save(*args, **kwargs)

    @property
    def u_end(self) -> int | None:
        return None if self.u_start is None else self.u_start + self.u_height - 1

    def clean(self):
        super().clean()
        if self.u_height is not None and self.u_height < 1:
            raise ValidationError({"u_height": "高度至少 1U"})
        if self.rack_id is None:
            return
        if self.u_start is None:
            raise ValidationError({"u_start": "放進機櫃要指定起始 U"})
        if self.u_start < 1 or self.u_end > self.rack.height:
            raise ValidationError({"u_start": f"超出機櫃範圍（1–{self.rack.height}U）"})
        clash = (
            Device.objects.filter(rack_id=self.rack_id, u_start__isnull=False, u_start__lte=self.u_end)
            .annotate(u_top=F("u_start") + F("u_height") - 1)
            .filter(u_top__gte=self.u_start)
            .exclude(pk=self.pk)
            .first()
        )
        if clash is not None:
            # No device name: the clashing device may be outside the caller's scope.
            raise ValidationError({"u_start": f"U{self.u_start}–U{self.u_end} 和已上架的設備重疊"})
