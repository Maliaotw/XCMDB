"""Agent 回報：納管狀態、負載快照與 7 天歷史.

XCMDB is not a monitoring system: it keeps what a host looks like *now* (one snapshot per agent)
and a short history (7 days of load samples) so the host page can draw a curve. Long-term trends
and alerts belong to Prometheus / Zabbix.

An agent is bound to exactly one host Resource (實體機、VM、雲主機). Its scope is that resource's
業務線 node, so moving the host to another line moves its agent data with it.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

#: resource kinds an agent can run on
HOST_KINDS = ("server", "vm", "cloud_instance")


class Agent(models.Model):
    resource = models.OneToOneField(
        "inventory.Resource", on_delete=models.CASCADE, related_name="agent", verbose_name="主機"
    )
    key_id = models.CharField("Key ID", max_length=24, unique=True, editable=False)
    #: secret = HMAC(AGENT_MASTER_KEY, key_id:salt). The secret itself is never stored.
    salt = models.CharField(max_length=64, editable=False)
    hostname = models.CharField("回報的主機名稱", max_length=128, blank=True, editable=False)
    agent_version = models.CharField("Agent 版本", max_length=32, blank=True, editable=False)
    interval = models.PositiveIntegerField("回報間隔（秒）", default=60, editable=False)
    last_seen_at = models.DateTimeField("最後回報", null=True, blank=True, editable=False, db_index=True)
    #: latest report: hardware, load, top processes, listening ports
    snapshot = models.JSONField("最新快照", default=dict, blank=True, editable=False)
    hardware_at = models.DateTimeField("硬體資訊時間", null=True, blank=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    created_at = models.DateTimeField("建立時間", auto_now_add=True)
    revoked_at = models.DateTimeField("撤銷時間", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "Agent"
        verbose_name_plural = "Agent"
        ordering = ["resource__name", "id"]

    def __str__(self) -> str:
        return f"{self.resource.name}（{self.key_id}）"


class AgentNonce(models.Model):
    """Seen nonces. The unique constraint is the replay check, and it holds across gunicorn
    workers because it lives in PostgreSQL (the old agent kept them in one process's memory)."""

    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="+")
    nonce = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["agent", "nonce"], name="uniq_agent_nonce")]

    def __str__(self) -> str:
        return self.nonce


class LoadSample(models.Model):
    """One load report. Kept AGENT_HISTORY_DAYS (7) days, then purged."""

    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="samples")
    at = models.DateTimeField("時間")
    cpu_percent = models.FloatField("CPU %")
    load1 = models.FloatField("load 1m")
    load5 = models.FloatField("load 5m")
    load15 = models.FloatField("load 15m")
    mem_percent = models.FloatField("記憶體 %")
    mem_used = models.BigIntegerField("記憶體已用 (bytes)")
    mem_total = models.BigIntegerField("記憶體總量 (bytes)")
    disk_percent = models.FloatField("根目錄磁碟 %", null=True)
    net_rx_bps = models.FloatField("網路收 (bytes/s)", null=True)
    net_tx_bps = models.FloatField("網路送 (bytes/s)", null=True)
    process_count = models.PositiveIntegerField("進程數", null=True)

    class Meta:
        verbose_name = "負載紀錄"
        verbose_name_plural = "負載紀錄"
        ordering = ["agent", "at"]
        indexes = [models.Index(fields=["agent", "at"]), models.Index(fields=["at"])]
        constraints = [
            models.CheckConstraint(condition=Q(cpu_percent__gte=0, cpu_percent__lte=100), name="sample_cpu_range"),
            models.CheckConstraint(condition=Q(mem_percent__gte=0, mem_percent__lte=100), name="sample_mem_range"),
        ]

    def __str__(self) -> str:
        return f"{self.agent_id} @ {self.at:%Y-%m-%d %H:%M}"
