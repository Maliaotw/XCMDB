"""通用審批：一張申請單，一個人送、另一個人核准或駁回.

The approval itself knows nothing about VMs. Each kind registers a handler (`registry.py`) that
is told when its request is decided: VM 申請 now, 正式環境配置下發 in phase 4.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.org.models import BusinessNode


class ApprovalKind(models.TextChoices):
    VM_PROVISION = "vm.provision", "VM 申請"
    CONFIG_PUSH = "config.push", "正式環境配置下發"


class ApprovalStatus(models.TextChoices):
    PENDING = "pending", "待核准"
    APPROVED = "approved", "已核准"
    REJECTED = "rejected", "已駁回"
    WITHDRAWN = "withdrawn", "已撤回"


DECIDED = (ApprovalStatus.APPROVED, ApprovalStatus.REJECTED)


class ApprovalRequest(models.Model):
    kind = models.CharField("類型", max_length=32, choices=ApprovalKind.choices)
    title = models.CharField("標題", max_length=200)
    #: who may decide: `approval.decide` on this node (or above it)
    node = models.ForeignKey(BusinessNode, on_delete=models.PROTECT, related_name="+", verbose_name="業務線")
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", verbose_name="申請人"
    )
    status = models.CharField("狀態", max_length=16, choices=ApprovalStatus.choices, default=ApprovalStatus.PENDING)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="審批人",
    )
    decided_at = models.DateTimeField("審批時間", null=True, blank=True)
    comment = models.TextField("審批意見", blank=True)
    created_at = models.DateTimeField("送出時間", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "申請單"
        verbose_name_plural = "申請單"
        ordering = ["-created_at", "-id"]
        constraints = [
            # Decided ⇔ someone decided, at some time. No half-decided rows.
            models.CheckConstraint(
                condition=(
                    Q(status__in=DECIDED, decided_by__isnull=False, decided_at__isnull=False)
                    | (~Q(status__in=DECIDED) & Q(decided_by__isnull=True, decided_at__isnull=True))
                ),
                name="approval_decided_fields",
            ),
            # Separation of duties, enforced where no code path can skip it.
            models.CheckConstraint(
                condition=Q(decided_by__isnull=True) | ~Q(decided_by=F("requester")),
                name="approval_not_self",
                violation_error_message="不能審批自己送出的申請",
            ),
        ]

    def __str__(self) -> str:
        return f"#{self.pk} {self.title}"
