from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import models

from apps.org.models import BusinessNode


class Permission(models.Model):
    code = models.CharField("權限碼", max_length=64, unique=True)
    name = models.CharField("名稱", max_length=64)
    group = models.CharField("分類", max_length=32)

    class Meta:
        verbose_name = "權限碼"
        verbose_name_plural = "權限碼"
        ordering = ["code"]

    def __str__(self) -> str:
        return self.code


class Role(models.Model):
    code = models.SlugField("代碼", max_length=32, unique=True)
    name = models.CharField("名稱", max_length=64)
    description = models.TextField("說明", blank=True)
    builtin = models.BooleanField("內建", default=False)
    permissions = models.ManyToManyField(Permission, related_name="roles", blank=True, verbose_name="權限")

    class Meta:
        verbose_name = "角色"
        verbose_name_plural = "角色"
        ordering = ["code"]

    def __str__(self) -> str:
        return self.name


class RoleBinding(models.Model):
    """Who (user or group) × which role × which 業務線節點 (and everything under it)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="role_bindings"
    )
    group = models.ForeignKey(Group, null=True, blank=True, on_delete=models.CASCADE, related_name="role_bindings")
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name="bindings")
    node = models.ForeignKey(BusinessNode, on_delete=models.CASCADE, related_name="role_bindings")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "角色綁定"
        verbose_name_plural = "角色綁定"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(user__isnull=False, group__isnull=True) | models.Q(user__isnull=True, group__isnull=False)
                ),
                name="binding_user_xor_group",
            ),
            models.UniqueConstraint(fields=["user", "role", "node"], name="uniq_user_role_node"),
            models.UniqueConstraint(fields=["group", "role", "node"], name="uniq_group_role_node"),
        ]

    def clean(self):
        if bool(self.user_id) == bool(self.group_id):
            raise ValidationError("使用者和群組要擇一")

    def __str__(self) -> str:
        who = self.user or self.group
        return f"{who} × {self.role} @ {self.node}"
