"""統一資源索引.

`Resource` is the concrete parent of every concrete resource type (multi-table inheritance):
實體機、網通、儲存、VM、雲主機、雲資料庫 each have their own table for their own columns,
and share one `inventory_resource` row for what lists, search and permissions need.
So "everything under 支付 / 支付 API / prod" is a single indexed query on one table, and the
index can never drift from the typed tables.
"""

from django.conf import settings
from django.db import models

from apps.org.models import BusinessNode


class ResourceKind(models.TextChoices):
    SERVER = "server", "伺服器"
    NETWORK = "network", "網通設備"
    STORAGE = "storage", "儲存設備"
    OTHER = "other", "其他設備"
    VM = "vm", "虛擬機"
    CLOUD_INSTANCE = "cloud_instance", "雲主機"
    CLOUD_DATABASE = "cloud_database", "雲資料庫"


class Source(models.TextChoices):
    IDC = "idc", "機房"
    VCENTER = "vcenter", "vCenter"
    AWS = "aws", "AWS"
    ALIYUN = "aliyun", "阿里雲"


class Status(models.TextChoices):
    IN_USE = "in_use", "使用中"
    IDLE = "idle", "閒置"
    MAINTENANCE = "maintenance", "維修中"
    RETIRED = "retired", "已下線"


class ManagedState(models.TextChoices):
    """納管狀態. Agent heartbeats arrive in phase 5; until then everything is 未納管."""

    MANAGED = "managed", "已納管"
    LOST = "lost", "失聯"
    UNMANAGED = "unmanaged", "未納管"


class Resource(models.Model):
    kind = models.CharField("類型", max_length=24, choices=ResourceKind.choices, editable=False, db_index=True)
    source = models.CharField("來源", max_length=16, choices=Source.choices, db_index=True)
    name = models.CharField("名稱", max_length=128, db_index=True)
    ip = models.GenericIPAddressField("IP", null=True, blank=True)
    status = models.CharField("狀態", max_length=16, choices=Status.choices, default=Status.IN_USE)
    managed_state = models.CharField(
        "納管狀態", max_length=16, choices=ManagedState.choices, default=ManagedState.UNMANAGED
    )
    node = models.ForeignKey(
        BusinessNode,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="resources",
        verbose_name="業務線節點",
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="owned_resources",
        verbose_name="負責人",
    )
    tags = models.JSONField("標籤", default=dict, blank=True)
    remark = models.TextField("備註", blank=True)
    # --- 採集（phase 2）: which source last reported this resource, and under what id ---
    collected_by = models.ForeignKey(
        "collect.CollectSource",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="resources",
        verbose_name="採集來源",
        editable=False,
    )
    external_id = models.CharField("來源端 ID", max_length=128, blank=True, editable=False)
    last_seen_at = models.DateTimeField("最後採集到", null=True, blank=True, editable=False)
    gone_at = models.DateTimeField(
        "消失時間", null=True, blank=True, editable=False, help_text="來源端已經沒有這個資源；資料留著保留歷史和歸屬"
    )
    created_at = models.DateTimeField("建立時間", auto_now_add=True)
    updated_at = models.DateTimeField("更新時間", auto_now=True)

    #: set by each subclass
    KIND: str = ""

    class Meta:
        verbose_name = "資源"
        verbose_name_plural = "資源"
        ordering = ["name", "id"]
        indexes = [models.Index(fields=["kind", "name"]), models.Index(fields=["node", "kind"])]
        constraints = [
            models.UniqueConstraint(
                fields=["collected_by", "external_id"],
                condition=models.Q(collected_by__isnull=False),
                name="uniq_external_id_per_source",
            )
        ]

    def save(self, *args, **kwargs):
        if self.KIND:
            self.kind = self.KIND
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name
