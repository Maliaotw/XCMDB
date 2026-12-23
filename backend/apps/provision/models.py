"""VM 申請：表單 → 待核准 → 佈建中 → 完成／失敗.

The state machine is the table `TRANSITIONS`; every move is a conditional UPDATE from the
expected state, so a double click, a retry racing the worker or two tabs can never move a
request twice. Provisioning state lives in the row (attempts, running, heartbeat), like the
collect jobs: the Celery message only says "provision request 7".
"""

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q

from apps.org.models import BusinessNode


class RequestStatus(models.TextChoices):
    DRAFT = "draft", "草稿"
    PENDING = "pending", "待核准"
    REJECTED = "rejected", "已駁回"
    WITHDRAWN = "withdrawn", "已撤回"
    PROVISIONING = "provisioning", "佈建中"
    DONE = "done", "完成"
    FAILED = "failed", "失敗"


S = RequestStatus

#: from → allowed targets (what each button does is in services.py)
TRANSITIONS: dict[str, set[str]] = {
    S.DRAFT: {S.PENDING, S.WITHDRAWN},
    S.PENDING: {S.PROVISIONING, S.REJECTED, S.WITHDRAWN},
    S.PROVISIONING: {S.DONE, S.FAILED},
    S.FAILED: {S.PROVISIONING},
    S.REJECTED: set(),
    S.WITHDRAWN: set(),
    S.DONE: set(),
}

#: a name may be reused once its request is over without a VM
OPEN_STATUSES = (S.DRAFT, S.PENDING, S.PROVISIONING, S.DONE, S.FAILED)


class GuestOS(models.TextChoices):
    UBUNTU_2404 = "ubuntu-24.04", "Ubuntu 24.04"
    ROCKY_9 = "rocky-9", "Rocky Linux 9"
    DEBIAN_12 = "debian-12", "Debian 12"
    WINDOWS_2022 = "windows-2022", "Windows Server 2022"


#: vSphere guestId for each choice
GUEST_IDS = {
    GuestOS.UBUNTU_2404: "ubuntu64Guest",
    GuestOS.ROCKY_9: "rockylinux_64Guest",
    GuestOS.DEBIAN_12: "debian12_64Guest",
    GuestOS.WINDOWS_2022: "windows2019srvNext_64Guest",
}


class Provisioner(models.TextChoices):
    VCSIM = "vsphere", "vCenter（本機是 vcsim）"
    SIM = "sim", "模擬（沒有對應的 vCenter 來源）"


vm_name_validator = RegexValidator(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$", "只能用小寫英數字和 -，開頭結尾不能是 -，最長 63 字"
)


class VMRequest(models.Model):
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="vm_requests", verbose_name="申請人"
    )
    node = models.ForeignKey(
        BusinessNode, on_delete=models.PROTECT, related_name="vm_requests", verbose_name="業務線（環境）"
    )
    cluster = models.ForeignKey(
        "virtualization.Cluster", on_delete=models.PROTECT, related_name="vm_requests", verbose_name="叢集"
    )
    name = models.CharField("VM 名稱", max_length=63, validators=[vm_name_validator])
    cpu = models.PositiveSmallIntegerField("vCPU", default=2, validators=[MinValueValidator(1), MaxValueValidator(32)])
    memory_gb = models.PositiveIntegerField(
        "記憶體 (GB)", default=4, validators=[MinValueValidator(1), MaxValueValidator(256)]
    )
    disk_gb = models.PositiveIntegerField(
        "磁碟 (GB)", default=60, validators=[MinValueValidator(10), MaxValueValidator(2048)]
    )
    network = models.CharField("網段（Port Group）", max_length=64, default="VM Network")
    os = models.CharField("作業系統", max_length=24, choices=GuestOS.choices, default=GuestOS.UBUNTU_2404)
    reason = models.TextField("用途", blank=True)

    status = models.CharField("狀態", max_length=16, choices=RequestStatus.choices, default=RequestStatus.DRAFT)
    approval = models.OneToOneField(
        "approvals.ApprovalRequest",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="vm_request",
        editable=False,
    )
    provisioner = models.CharField("佈建方式", max_length=16, choices=Provisioner.choices, blank=True, editable=False)
    vm = models.ForeignKey(
        "virtualization.VirtualMachine",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
        verbose_name="建出的 VM",
    )
    #: kept even if the VM row is deleted later
    vm_uuid = models.CharField("VM UUID", max_length=64, blank=True, editable=False)
    attempts = models.PositiveSmallIntegerField("已佈建次數", default=0, editable=False)
    max_attempts = models.PositiveSmallIntegerField("最多佈建次數", default=3, editable=False)
    running = models.BooleanField("佈建中（有 worker 在做）", default=False, editable=False)
    heartbeat_at = models.DateTimeField("最後心跳", null=True, blank=True, editable=False)
    error = models.TextField("失敗原因", blank=True, editable=False)
    log = models.TextField("佈建日誌", blank=True, editable=False)
    created_at = models.DateTimeField("建立時間", auto_now_add=True, db_index=True)
    submitted_at = models.DateTimeField("送出時間", null=True, blank=True, editable=False)
    finished_at = models.DateTimeField("完成時間", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "VM 申請"
        verbose_name_plural = "VM 申請"
        ordering = ["-created_at", "-id"]
        constraints = [
            # Two open requests can't ask for the same VM name in the same cluster and environment.
            # (Per environment, not per cluster: a cluster-wide check would let another line probe
            # names it can't see. vCenter itself still refuses a duplicate name at build time.)
            models.UniqueConstraint(
                fields=["cluster", "node", "name"],
                condition=Q(status__in=OPEN_STATUSES),
                name="uniq_open_vm_request_name",
                violation_error_message="這個環境在這個叢集已經有同名的申請",
            ),
            models.CheckConstraint(
                condition=Q(status__in=(RequestStatus.DRAFT, RequestStatus.WITHDRAWN)) | Q(submitted_at__isnull=False),
                name="vm_request_submitted_at",
            ),
            models.CheckConstraint(
                condition=~Q(status=RequestStatus.DONE) | ~Q(vm_uuid=""), name="vm_request_done_has_uuid"
            ),
            models.CheckConstraint(
                condition=Q(running=False) | Q(status=RequestStatus.PROVISIONING),
                name="vm_request_running_only_provisioning",
            ),
        ]

    def __str__(self) -> str:
        return f"VM 申請 #{self.pk} {self.name}"
