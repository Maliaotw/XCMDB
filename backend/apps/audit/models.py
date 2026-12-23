"""操作稽核：誰在什麼時候對什麼做了什麼.

Append-only. A database trigger (migration 0002) refuses every UPDATE and DELETE on this table,
so not even code with a bug — or someone with the app's DB login and a SQL prompt — can quietly
rewrite history. That is also why nothing here is a real foreign key: deleting a user or a
業務線節點 must not need to touch (or be blocked by) old audit rows. Who and where are kept as
snapshots (`actor_name`, `node_path`, `node_name`).
"""

from django.conf import settings
from django.db import models


class AuditAction(models.TextChoices):
    CREATE = "create", "新增"
    UPDATE = "update", "修改"
    DELETE = "delete", "刪除"
    LOGIN = "login", "登入"
    LOGIN_FAILED = "login_failed", "登入失敗"
    RUN = "run", "觸發採集"
    CANCEL = "cancel", "取消"
    SUBMIT = "submit", "送出申請"
    WITHDRAW = "withdraw", "撤回申請"
    APPROVE = "approve", "核准"
    REJECT = "reject", "駁回"
    RETRY = "retry", "重試"
    PROVISION = "provision", "佈建完成"
    PROVISION_FAILED = "provision_failed", "佈建失敗"
    TOKEN_CREATE = "token_create", "建立 API Token"
    TOKEN_REVOKE = "token_revoke", "撤銷 API Token"
    CONFIG_RUN = "config_run", "建立配置下發"
    CONFIG_DONE = "config_done", "配置下發結束"
    AGENT_REGISTER = "agent_register", "註冊 Agent"
    AGENT_REVOKE = "agent_revoke", "撤銷 Agent"


class AuditLog(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
        verbose_name="操作者",
    )
    actor_name = models.CharField("操作者名稱", max_length=150, blank=True)
    action = models.CharField("動作", max_length=24, choices=AuditAction.choices, db_index=True)
    target_type = models.CharField("對象類型", max_length=32, db_index=True)
    target_id = models.CharField("對象 ID", max_length=64, blank=True)
    target_name = models.CharField("對象名稱", max_length=200, blank=True)
    #: 業務線 the target belonged to at the time ("" = platform-level: only a 公司-node binding sees it)
    node_path = models.CharField("業務線路徑", max_length=255, blank=True, db_index=True)
    node_name = models.CharField("業務線", max_length=255, blank=True)
    #: the line it was moved out of, if this change moved it: that line can still read the row
    prev_node_path = models.CharField("移出的業務線路徑", max_length=255, blank=True, db_index=True)
    #: [{"field", "label", "old", "new", "node_id"?}]
    changes = models.JSONField("欄位差異", default=list, blank=True)
    ip = models.GenericIPAddressField("來源 IP", null=True, blank=True)
    via = models.CharField("登入方式", max_length=16, blank=True, help_text="web（JWT）或 token（API Token）")
    created_at = models.DateTimeField("時間", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "稽核紀錄"
        verbose_name_plural = "稽核紀錄"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["target_type", "target_id", "-created_at"])]

    def __str__(self) -> str:
        return f"{self.actor_name} {self.get_action_display()} {self.target_name}"
