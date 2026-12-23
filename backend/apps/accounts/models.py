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
