"""業務線樹：公司 → 業務線 → 服務 → 環境.

Stored as a materialized path (`/1/5/9/`) so "this node and everything under it" is one
indexed `LIKE '/1/5/%'` instead of a recursive query.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Value
from django.db.models.functions import Concat, Length, Substr


class NodeKind(models.TextChoices):
    COMPANY = "company", "公司"
    LINE = "line", "業務線"
    SERVICE = "service", "服務"
    ENV = "env", "環境"


ALLOWED_CHILD = {
    NodeKind.COMPANY: NodeKind.LINE,
    NodeKind.LINE: NodeKind.SERVICE,
    NodeKind.SERVICE: NodeKind.ENV,
}


class BusinessNodeQuerySet(models.QuerySet):
    def subtree_of(self, paths):
        """Nodes at or under any of the given paths."""
        q = models.Q()
        for p in paths:
            q |= models.Q(path__startswith=p)
        return self.filter(q) if paths else self.none()


class BusinessNode(models.Model):
    name = models.CharField("名稱", max_length=64)
    code = models.SlugField("代碼", max_length=64)
    kind = models.CharField("層級", max_length=16, choices=NodeKind.choices)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children", verbose_name="上層"
    )
    path = models.CharField(max_length=255, editable=False, db_index=True)
    depth = models.PositiveSmallIntegerField(editable=False, default=0)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="負責人",
    )
    description = models.TextField("說明", blank=True)
    sort = models.PositiveSmallIntegerField("排序", default=0)

    objects = BusinessNodeQuerySet.as_manager()

    class Meta:
        verbose_name = "業務線節點"
        verbose_name_plural = "業務線節點"
        ordering = ["path"]
        constraints = [
            models.UniqueConstraint(fields=["parent", "code"], name="uniq_node_code_per_parent"),
            models.UniqueConstraint(fields=["code"], condition=models.Q(parent__isnull=True), name="uniq_root_code"),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def is_root(self) -> bool:
        return self.parent_id is None

    def clean(self):
        if self.parent is None:
            if self.kind != NodeKind.COMPANY:
                raise ValidationError({"parent": "只有「公司」可以沒有上層"})
            return
        expected = ALLOWED_CHILD.get(self.parent.kind)
        if expected is None:
            raise ValidationError({"parent": "「環境」底下不能再加節點"})
        if self.kind != expected:
            raise ValidationError({"kind": f"{self.parent.get_kind_display()}底下只能加{NodeKind(expected).label}"})
        if self.pk and self.parent.path.startswith(self.path):
            raise ValidationError({"parent": "不能把節點移到自己底下"})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            old_path = None
            if self.pk is not None:
                old_path = type(self).objects.filter(pk=self.pk).values_list("path", flat=True).first()
            super().save(*args, **kwargs)
            parent_path = "/"
            if self.parent_id:
                # Re-read under a row lock: a concurrent move of the parent may have changed its path
                # after our copy of it was loaded.
                parent_path = (
                    type(self)
                    .objects.select_for_update()
                    .filter(pk=self.parent_id)
                    .values_list("path", flat=True)
                    .get()
                )
            new_path = f"{parent_path}{self.pk}/"
            if new_path != self.path or old_path is None:
                self.path = new_path
                self.depth = new_path.count("/") - 2
                type(self).objects.filter(pk=self.pk).update(path=self.path, depth=self.depth)
            if old_path and old_path != new_path:
                self._move_descendants(old_path, new_path)

    def _move_descendants(self, old_path: str, new_path: str) -> None:
        delta = new_path.count("/") - old_path.count("/")
        type(self).objects.filter(path__startswith=old_path).exclude(pk=self.pk).update(
            path=Concat(Value(new_path), Substr(F("path"), Length(Value(old_path)) + 1)),
            depth=F("depth") + delta,
        )

    def ancestors_paths(self) -> list[str]:
        parts = [p for p in self.path.split("/") if p]
        return ["/" + "/".join(parts[: i + 1]) + "/" for i in range(len(parts))]

    def full_name(self) -> str:
        ids = [int(p) for p in self.path.split("/") if p]
        names = dict(type(self).objects.filter(pk__in=ids).values_list("pk", "name"))
        return " / ".join(names[i] for i in ids if i in names)
