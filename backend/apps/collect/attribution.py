"""自動歸屬：which business node a newly collected resource belongs to.

1. Explicit `AttributionRule`s, lowest priority number first (名稱前綴, 標籤等於).
2. The tag convention: `business` = 業務線代碼, `service` = 服務代碼, `env` = 環境代碼 — the
   deepest node that matches wins (business+service+env → that env; business only → the line).
3. Nothing matches → None (未歸屬), which is itself the report 維運 works through.

Only resources with no node are ever attributed: a manual assignment is never overwritten.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.org.models import BusinessNode, NodeKind

from .models import AttributionRule, RuleMatch


@dataclass(frozen=True)
class Match:
    node: BusinessNode
    reason: str


class Attributor:
    def __init__(self):
        nodes = list(BusinessNode.objects.all())
        self.by_parent_code: dict[tuple[int | None, str], BusinessNode] = {(n.parent_id, n.code): n for n in nodes}
        self.roots = [n for n in nodes if n.kind == NodeKind.COMPANY]
        self.rules = list(AttributionRule.objects.filter(enabled=True).select_related("node"))

    def resolve(self, name: str, tags: dict[str, str]) -> Match | None:
        for rule in self.rules:
            if rule.match == RuleMatch.NAME_PREFIX and name.startswith(rule.value):
                return Match(rule.node, f"規則：名稱以「{rule.value}」開頭")
            if rule.match == RuleMatch.TAG and tags.get(rule.key) == rule.value:
                return Match(rule.node, f"規則：標籤 {rule.key}={rule.value}")
        return self._convention(tags)

    def _convention(self, tags: dict[str, str]) -> Match | None:
        business = (tags.get("business") or "").strip().lower()
        if not business:
            return None
        for root in self.roots:
            line = self.by_parent_code.get((root.pk, business))
            if line is None:
                continue
            node, used = line, [f"business={business}"]
            service = (tags.get("service") or "").strip().lower()
            svc = self.by_parent_code.get((line.pk, service)) if service else None
            if svc is not None:
                node, used = svc, [*used, f"service={service}"]
                env = (tags.get("env") or "").strip().lower()
                env_node = self.by_parent_code.get((svc.pk, env)) if env else None
                if env_node is not None:
                    node, used = env_node, [*used, f"env={env}"]
            return Match(node, "標籤 " + "、".join(used))
        return None
