"""設備埠對埠的連線（網路拓樸的邊）. Seed data creates them; LLDP auto-discovery is out of scope."""

from django.db import models
from django.db.models import F, Q


class Link(models.Model):
    """A is the upstream side (core → aggregation → ToR → server), so the graph can be drawn top-down."""

    a = models.ForeignKey("assets.Device", on_delete=models.CASCADE, related_name="links_a", verbose_name="A 端設備")
    a_port = models.CharField("A 端埠", max_length=32)
    b = models.ForeignKey("assets.Device", on_delete=models.CASCADE, related_name="links_b", verbose_name="B 端設備")
    b_port = models.CharField("B 端埠", max_length=32)
    speed_gbps = models.PositiveIntegerField("速率 (Gbps)", default=25)
    remark = models.CharField("備註", max_length=200, blank=True)

    class Meta:
        verbose_name = "連線"
        verbose_name_plural = "連線"
        ordering = ["a_id", "a_port"]
        constraints = [
            models.CheckConstraint(condition=~Q(a=F("b")), name="link_not_self"),
            # One cable per port, on either side.
            models.UniqueConstraint(fields=["a", "a_port"], name="uniq_link_a_port"),
            models.UniqueConstraint(fields=["b", "b_port"], name="uniq_link_b_port"),
        ]

    def __str__(self) -> str:
        return f"{self.a}:{self.a_port} ↔ {self.b}:{self.b_port}"
