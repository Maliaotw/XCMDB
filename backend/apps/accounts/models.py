from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    display_name = models.CharField("顯示名稱", max_length=64, blank=True)

    class Meta:
        verbose_name = "使用者"
        verbose_name_plural = "使用者"
        ordering = ["username"]

    def __str__(self) -> str:
        return self.display_name or self.username


class LoginLog(models.Model):
    username = models.CharField("帳號", max_length=150)
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="login_logs")
    success = models.BooleanField("成功")
    ip = models.GenericIPAddressField("來源 IP", null=True, blank=True)
    user_agent = models.CharField("User-Agent", max_length=255, blank=True)
    created_at = models.DateTimeField("時間", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "登入紀錄"
        verbose_name_plural = "登入紀錄"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.username} {'成功' if self.success else '失敗'} @ {self.created_at:%Y-%m-%d %H:%M}"


class ApiToken(models.Model):
    """給自動化腳本用的 Token：`Authorization: Token xcmdb_<prefix>_<secret>`.

    Only a SHA-256 of the token is stored; the plain text is shown once, at creation. A token can
    never do more than its owner, and only the permission codes (and 業務線 subtree) it was issued
    for. It expires, and it cannot create or revoke tokens itself.
    """

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="api_tokens")
    name = models.CharField("名稱", max_length=64)
    prefix = models.CharField("前綴", max_length=12, unique=True)
    digest = models.CharField(max_length=64, unique=True, editable=False)
    codes = models.JSONField("允許的權限碼", default=list)
    node = models.ForeignKey(
        "org.BusinessNode",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name="限定業務線",
        help_text="留空＝不另外限定（仍不超過擁有者的範圍）",
    )
    expires_at = models.DateTimeField("到期時間")
    last_used_at = models.DateTimeField("最後使用", null=True, blank=True)
    revoked_at = models.DateTimeField("撤銷時間", null=True, blank=True)
    created_at = models.DateTimeField("建立時間", auto_now_add=True)

    class Meta:
        verbose_name = "API Token"
        verbose_name_plural = "API Token"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.name}（{self.prefix}…）"

    @property
    def active(self) -> bool:
        from django.utils import timezone

        return self.revoked_at is None and self.expires_at > timezone.now()

    def limit_for(self, code: str):
        """The most this token allows for `code`, before intersecting with the owner's grants."""
        from apps.rbac.services import EVERYTHING, NOTHING, Scope

        if code not in self.codes:
            return NOTHING
        if self.node_id is None:
            return EVERYTHING
        return Scope(paths=(self.node.path,))
