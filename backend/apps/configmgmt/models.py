"""配置管理：模板 → 版本 → 下發任務 → 逐台結果.

A template is *data*, never a playbook. Its version holds a Jinja2 file (or a list of system
users) that XCMDB renders itself, in a sandbox, per host; the executor (Ansible) only ships the
rendered result. So whoever may edit a template can change what lands on the hosts in their scope,
and nothing else: no lookup, no shell on the worker, no other line's hosts.

Variables come from four places, later ones winning: the version's defaults → the template's
overrides on each 業務線 node from 公司 down to the 環境 → the override on the host itself.
"""

from django.conf import settings
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import Q

from apps.org.models import BusinessNode


class TemplateKind(models.TextChoices):
    FILE = "file", "設定檔（Jinja2）"
    USERS = "users", "系統使用者"


class Validator(models.TextChoices):
    NONE = "none", "不檢查"
    SSHD = "sshd", "sshd -t（sshd 設定）"


#: the command Ansible runs on the host before replacing the file (%s = the new file)
VALIDATE_COMMANDS = {Validator.NONE: None, Validator.SSHD: "/usr/sbin/sshd -t -f %s"}

dest_validator = RegexValidator(r"^/(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$", "要寫絕對路徑，只能用英數字、底線、點、-")
mode_validator = RegexValidator(r"^0[0-7]{3}$", "權限要像 0644")
code_validator = RegexValidator(r"^[a-z0-9]+(?:-[a-z0-9]+)*$", "只能用小寫英數字和 -")
ssh_user_validator = RegexValidator(r"^[a-z_][a-z0-9_-]{0,31}$", "Linux 帳號名稱格式不對")
address_validator = RegexValidator(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.:-]*[A-Za-z0-9])?$", "只能填 IP 或主機名稱")


class ConfigTemplate(models.Model):
    name = models.CharField("名稱", max_length=64)
    code = models.CharField("代碼", max_length=64, validators=[code_validator])
    kind = models.CharField("類型", max_length=16, choices=TemplateKind.choices, default=TemplateKind.FILE)
    description = models.TextField("說明", blank=True)
    node = models.ForeignKey(
        BusinessNode,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="config_templates",
        verbose_name="所屬業務線",
        help_text="留空＝平台共用模板（各業務線都能拿來下發，只有綁在公司節點的人能改）",
    )
    created_at = models.DateTimeField("建立時間", auto_now_add=True)
    updated_at = models.DateTimeField("更新時間", auto_now=True)

    class Meta:
        verbose_name = "配置模板"
        verbose_name_plural = "配置模板"
        ordering = ["name", "id"]
        # Unique per owner, not globally: a global check would tell one line that another line's
        # (invisible) template uses a code.
        constraints = [
            models.UniqueConstraint(
                fields=["node", "code"], condition=Q(node__isnull=False), name="uniq_template_code_per_node"
            ),
            models.UniqueConstraint(
                fields=["code"], condition=Q(node__isnull=True), name="uniq_platform_template_code"
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def latest_version(self):
        return self.versions.order_by("-number").first()


class TemplateVersion(models.Model):
    """Immutable: editing a template makes a new version; re-running an old one is the rollback."""

    template = models.ForeignKey(ConfigTemplate, on_delete=models.PROTECT, related_name="versions", verbose_name="模板")
    number = models.PositiveIntegerField("版本", editable=False)
    content = models.TextField("內容（Jinja2）", blank=True, help_text="設定檔類型才用")
    dest = models.CharField("目的路徑", max_length=255, blank=True, validators=[dest_validator])
    mode = models.CharField("檔案權限", max_length=4, default="0644", validators=[mode_validator])
    validate = models.CharField("寫入前檢查", max_length=16, choices=Validator.choices, default=Validator.NONE)
    defaults = models.JSONField("預設變數", default=dict, blank=True)
    note = models.CharField("這版改了什麼", max_length=200, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+", editable=False
    )
    created_at = models.DateTimeField("建立時間", auto_now_add=True)

    class Meta:
        verbose_name = "模板版本"
        verbose_name_plural = "模板版本"
        ordering = ["template", "-number"]
        constraints = [
            models.UniqueConstraint(fields=["template", "number"], name="uniq_template_version_number"),
        ]

    def __str__(self) -> str:
        return f"{self.template.name} v{self.number}"


class TemplateVars(models.Model):
    """變數覆蓋 on one 業務線 node or on one host, for one template."""

    template = models.ForeignKey(ConfigTemplate, on_delete=models.CASCADE, related_name="overrides")
    node = models.ForeignKey(
        BusinessNode, null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="業務線節點"
    )
    resource = models.ForeignKey(
        "inventory.Resource", null=True, blank=True, on_delete=models.CASCADE, related_name="+", verbose_name="主機"
    )
    values = models.JSONField("變數", default=dict, blank=True)
    updated_at = models.DateTimeField("更新時間", auto_now=True)

    class Meta:
        verbose_name = "變數覆蓋"
        verbose_name_plural = "變數覆蓋"
        constraints = [
            models.CheckConstraint(
                condition=(Q(node__isnull=False, resource__isnull=True) | Q(node__isnull=True, resource__isnull=False)),
                name="template_vars_node_xor_resource",
            ),
            models.UniqueConstraint(
                fields=["template", "node"], condition=Q(node__isnull=False), name="uniq_template_vars_node"
            ),
            models.UniqueConstraint(
                fields=["template", "resource"], condition=Q(resource__isnull=False), name="uniq_template_vars_resource"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.template} @ {self.node or self.resource}"


class HostAccess(models.Model):
    """可下發主機：how XCMDB reaches a host over SSH. The key itself is never in the database."""

    resource = models.OneToOneField(
        "inventory.Resource", on_delete=models.CASCADE, related_name="config_access", verbose_name="主機"
    )
    address = models.CharField(
        "連線位址",
        max_length=253,
        blank=True,
        validators=[address_validator],
        help_text="留空就用資源的 IP；可以填管理網段 IP 或主機名稱",
    )
    port = models.PositiveIntegerField("SSH 埠", default=22)
    user = models.CharField("SSH 帳號", max_length=32, default="root", validators=[ssh_user_validator])
    enabled = models.BooleanField("允許下發", default=True)
    created_at = models.DateTimeField("建立時間", auto_now_add=True)

    class Meta:
        verbose_name = "可下發主機"
        verbose_name_plural = "可下發主機"
        ordering = ["resource__name"]
        constraints = [
            models.CheckConstraint(condition=Q(port__gte=1, port__lte=65535), name="host_access_port_range"),
        ]

    def __str__(self) -> str:
        return f"{self.resource.name} ({self.user}@{self.target_address}:{self.port})"

    @property
    def target_address(self) -> str:
        return self.address or (self.resource.ip or "")


class RunMode(models.TextChoices):
    CHECK = "check", "dry-run（只看差異）"
    APPLY = "apply", "正式下發"


class RunStatus(models.TextChoices):
    AWAITING_APPROVAL = "awaiting_approval", "待核准"
    REJECTED = "rejected", "已駁回"
    QUEUED = "queued", "排隊中"
    RUNNING = "running", "執行中"
    SUCCEEDED = "succeeded", "成功"
    PARTIAL = "partial", "部分失敗"
    FAILED = "failed", "失敗"
    CANCELLED = "cancelled", "已取消"


R = RunStatus

#: from → allowed targets
TRANSITIONS: dict[str, set[str]] = {
    R.AWAITING_APPROVAL: {R.QUEUED, R.REJECTED, R.CANCELLED},
    R.QUEUED: {R.RUNNING, R.CANCELLED},
    R.RUNNING: {R.SUCCEEDED, R.PARTIAL, R.FAILED},
    R.REJECTED: set(),
    R.SUCCEEDED: set(),
    R.PARTIAL: set(),
    R.FAILED: set(),
    R.CANCELLED: set(),
}
FINISHED = (R.SUCCEEDED, R.PARTIAL, R.FAILED)


class ConfigRun(models.Model):
    """One 下發任務: one template version, a frozen list of hosts, dry-run or for real."""

    version = models.ForeignKey(TemplateVersion, on_delete=models.PROTECT, related_name="runs", verbose_name="模板版本")
    node = models.ForeignKey(
        BusinessNode, on_delete=models.PROTECT, related_name="config_runs", verbose_name="目標業務線"
    )
    mode = models.CharField("方式", max_length=8, choices=RunMode.choices)
    status = models.CharField("狀態", max_length=20, choices=RunStatus.choices, default=RunStatus.QUEUED)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", verbose_name="下發人"
    )
    #: hosts under a 環境 named prod make a real push wait for 審批
    needs_approval = models.BooleanField("要審批", default=False, editable=False)
    approval = models.OneToOneField(
        "approvals.ApprovalRequest",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="config_run",
        editable=False,
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
        verbose_name="根據哪次任務",
        help_text="從 dry-run 轉正式、重跑失敗的主機、或用舊版重跑（回滾）",
    )
    executor = models.CharField("執行器", max_length=16, blank=True, editable=False)
    stats = models.JSONField("結果統計", default=dict, blank=True, editable=False)
    error = models.TextField("失敗原因", blank=True, editable=False)
    log = models.TextField("日誌", blank=True, editable=False)
    running = models.BooleanField("有 worker 在做", default=False, editable=False)
    attempts = models.PositiveSmallIntegerField("已執行次數", default=0, editable=False)
    heartbeat_at = models.DateTimeField("最後心跳", null=True, blank=True, editable=False)
    created_at = models.DateTimeField("建立時間", auto_now_add=True, db_index=True)
    started_at = models.DateTimeField("開始時間", null=True, blank=True, editable=False)
    finished_at = models.DateTimeField("結束時間", null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "下發任務"
        verbose_name_plural = "下發任務"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(running=False) | Q(status=RunStatus.RUNNING), name="config_run_running_only_running"
            ),
            # A dry-run changes nothing, so it never waits for anyone.
            models.CheckConstraint(
                condition=Q(mode=RunMode.APPLY) | Q(needs_approval=False), name="config_run_check_never_approval"
            ),
            # A push that needs 審批 can't be queued without an approval row.
            models.CheckConstraint(
                condition=Q(needs_approval=False) | Q(approval__isnull=False), name="config_run_approval_present"
            ),
        ]

    def __str__(self) -> str:
        return f"下發 #{self.pk} {self.version}"


class HostStatus(models.TextChoices):
    PENDING = "pending", "等待中"
    RUNNING = "running", "執行中"
    OK = "ok", "沒有變更"
    CHANGED = "changed", "有變更"
    FAILED = "failed", "失敗"
    UNREACHABLE = "unreachable", "連不上"
    SKIPPED = "skipped", "沒有執行"


HOST_FAILED = (HostStatus.FAILED, HostStatus.UNREACHABLE)


class ConfigRunHost(models.Model):
    """逐台結果. Name and address are snapshots: the result stays readable if the host goes away."""

    run = models.ForeignKey(ConfigRun, on_delete=models.CASCADE, related_name="hosts")
    resource = models.ForeignKey(
        "inventory.Resource", null=True, on_delete=models.SET_NULL, related_name="+", verbose_name="主機"
    )
    name = models.CharField("主機名稱", max_length=128)
    address = models.CharField("連線位址", max_length=253)
    status = models.CharField("結果", max_length=16, choices=HostStatus.choices, default=HostStatus.PENDING)
    diff = models.TextField("差異", blank=True)
    message = models.TextField("訊息", blank=True)
    variables = models.JSONField("實際用到的變數", default=dict, blank=True)
    finished_at = models.DateTimeField("完成時間", null=True, blank=True)

    class Meta:
        verbose_name = "逐台結果"
        verbose_name_plural = "逐台結果"
        ordering = ["run", "name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["run", "resource"], name="uniq_run_host"),
        ]

    def __str__(self) -> str:
        return f"{self.name}: {self.get_status_display()}"
