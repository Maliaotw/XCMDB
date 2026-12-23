"""採集：來源、任務、變更紀錄、歸屬規則.

A collector turns one upstream (vCenter, iDRAC/Redfish, AWS, 阿里雲) into a plain `Snapshot`;
the reconciler compares it with the CMDB and writes only the differences as `ChangeRecord`s.
Credentials are never stored: `credential_env` names environment variables to read.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.org.models import BusinessNode


class SourceKind(models.TextChoices):
    VCENTER = "vcenter", "vCenter"
    REDFISH = "redfish", "iDRAC（Redfish）"
    AWS = "aws", "AWS"
    ALIYUN = "aliyun", "阿里雲"


class CollectSource(models.Model):
    name = models.CharField("名稱", max_length=64, unique=True)
    kind = models.CharField("類型", max_length=16, choices=SourceKind.choices)
    endpoint = models.CharField(
        "位址", max_length=255, blank=True, help_text="vCenter/iDRAC 位址；雲端留空用官方位址，填了就改連模擬器"
    )
    config = models.JSONField("設定", default=dict, blank=True, help_text="例如 regions、verify_tls")
    credential_env = models.CharField(
        "憑證環境變數前綴",
        max_length=64,
        blank=True,
        help_text="例如 XCMDB_VCSIM：讀 XCMDB_VCSIM_USERNAME / _PASSWORD 或 _ACCESS_KEY_ID / _ACCESS_KEY_SECRET",
    )
    node = models.ForeignKey(
        BusinessNode,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="collect_sources",
        verbose_name="所屬業務線",
        help_text="留空＝平台級（只有綁在公司節點的人看得到）",
    )
    enabled = models.BooleanField("啟用", default=True)
    interval_minutes = models.PositiveIntegerField("排程間隔（分鐘）", default=0, help_text="0＝只手動")
    vcenter = models.ForeignKey(
        "virtualization.VCenter", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    cloud_account = models.ForeignKey(
        "cloud.CloudAccount", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "採集來源"
        verbose_name_plural = "採集來源"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class JobStatus(models.TextChoices):
    PENDING = "pending", "排隊中"
    RUNNING = "running", "執行中"
    SUCCEEDED = "succeeded", "成功"
    FAILED = "failed", "失敗"
    CANCELLED = "cancelled", "已取消"


ACTIVE_STATUSES = (JobStatus.PENDING, JobStatus.RUNNING)


class JobTrigger(models.TextChoices):
    MANUAL = "manual", "手動"
    SCHEDULE = "schedule", "排程"


class Job(models.Model):
    """One collection run of one source. At most one active (排隊中/執行中) job per source."""

    source = models.ForeignKey(CollectSource, on_delete=models.CASCADE, related_name="jobs", verbose_name="來源")
    trigger = models.CharField("觸發方式", max_length=16, choices=JobTrigger.choices, default=JobTrigger.MANUAL)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    status = models.CharField("狀態", max_length=16, choices=JobStatus.choices, default=JobStatus.PENDING)
    attempts = models.PositiveSmallIntegerField("已執行次數", default=0)
    max_attempts = models.PositiveSmallIntegerField("最多執行次數", default=3)
    progress = models.PositiveSmallIntegerField("進度 (%)", default=0)
    stats = models.JSONField("結果統計", default=dict, blank=True)
    error = models.TextField("失敗原因", blank=True)
    log = models.TextField("日誌", blank=True)
    cancel_requested = models.BooleanField("要求取消", default=False)
    task_id = models.CharField(max_length=64, blank=True, editable=False)
    heartbeat_at = models.DateTimeField("最後心跳", null=True, blank=True)
    created_at = models.DateTimeField("建立時間", auto_now_add=True, db_index=True)
    started_at = models.DateTimeField("開始時間", null=True, blank=True)
    finished_at = models.DateTimeField("結束時間", null=True, blank=True)

    class Meta:
        verbose_name = "採集任務"
        verbose_name_plural = "採集任務"
        ordering = ["-created_at", "-id"]
        constraints = [
            # Two clicks on 立即採集 (or a click racing the scheduler) can never start two runs.
            models.UniqueConstraint(
                fields=["source"],
                condition=Q(status__in=ACTIVE_STATUSES),
                name="one_active_job_per_source",
                violation_error_message="這個來源已經有任務在排隊或執行",
            ),
            models.CheckConstraint(condition=Q(progress__lte=100), name="job_progress_max_100"),
        ]

    def __str__(self) -> str:
        return f"#{self.pk} {self.source}"

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES


class ChangeAction(models.TextChoices):
    CREATED = "created", "新增"
    UPDATED = "updated", "更新"
    GONE = "gone", "消失"
    RESTORED = "restored", "重新出現"


class ChangeRecord(models.Model):
    """What a collection run changed on one resource. Scoped by the resource's current node."""

    job = models.ForeignKey(Job, null=True, blank=True, on_delete=models.SET_NULL, related_name="changes")
    source = models.ForeignKey(CollectSource, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    resource = models.ForeignKey(
        "inventory.Resource", null=True, blank=True, on_delete=models.SET_NULL, related_name="changes"
    )
    resource_kind = models.CharField("資源類型", max_length=24)
    resource_name = models.CharField("資源名稱", max_length=128)
    action = models.CharField("動作", max_length=16, choices=ChangeAction.choices)
    #: [{"field": "power_state", "label": "電源", "old": "on", "new": "off"}, ...]
    changes = models.JSONField("欄位差異", default=list, blank=True)
    created_at = models.DateTimeField("時間", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "變更紀錄"
        verbose_name_plural = "變更紀錄"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["resource", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.get_action_display()} {self.resource_name}"


class RuleMatch(models.TextChoices):
    NAME_PREFIX = "name_prefix", "名稱前綴"
    TAG = "tag", "標籤等於"


class AttributionRule(models.Model):
    """Explicit rule for 自動歸屬. Checked before the built-in tag convention (business/service/env)."""

    priority = models.PositiveSmallIntegerField("優先順序", default=100, help_text="數字小的先比對")
    match = models.CharField("比對方式", max_length=16, choices=RuleMatch.choices)
    key = models.CharField("標籤鍵", max_length=64, blank=True, help_text="比對方式是標籤時才用")
    value = models.CharField("值", max_length=128)
    node = models.ForeignKey(BusinessNode, on_delete=models.CASCADE, related_name="+", verbose_name="歸到")
    enabled = models.BooleanField("啟用", default=True)

    class Meta:
        verbose_name = "歸屬規則"
        verbose_name_plural = "歸屬規則"
        ordering = ["priority", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(match=RuleMatch.NAME_PREFIX) | ~Q(key=""), name="tag_rule_needs_key"),
        ]

    def __str__(self) -> str:
        return f"{self.get_match_display()} {self.key}={self.value} → {self.node}"
