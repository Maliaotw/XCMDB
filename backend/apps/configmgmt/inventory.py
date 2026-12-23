"""主機清單從 CMDB 來：一個業務線節點底下、有登記 SSH 連線方式的主機.

The CMDB is the single source of truth for "which hosts are 支付 / 支付 API / prod": the same
subtree query that filters lists and permissions picks the hosts a push goes to.
"""

from __future__ import annotations

from django.conf import settings

from apps.org.models import BusinessNode, NodeKind

from .models import ConfigTemplate, HostAccess, TemplateVars, TemplateVersion
from .rendering import HostContext, merge


def hosts_under(node: BusinessNode, *, resource_ids=None, tags: dict | None = None):
    """可下發主機 at or under `node` that are still there and have somewhere to connect to."""
    qs = (
        HostAccess.objects.filter(
            enabled=True, resource__node__path__startswith=node.path, resource__gone_at__isnull=True
        )
        .select_related("resource__node")
        .order_by("resource__name", "resource_id")
    )
    if resource_ids is not None:
        qs = qs.filter(resource_id__in=list(resource_ids))
    if tags:
        qs = qs.filter(resource__tags__contains=tags)
    return [a for a in qs if a.target_address]


def _path_nodes(node: BusinessNode | None) -> list[BusinessNode]:
    if node is None:
        return []
    ids = [int(p) for p in node.path.split("/") if p]
    by_id = BusinessNode.objects.in_bulk(ids)
    return [by_id[i] for i in ids if i in by_id]


def needs_approval(nodes: list[BusinessNode]) -> bool:
    codes = set(settings.CONFIG_APPROVAL_ENV_CODES)
    return any(n.kind == NodeKind.ENV and n.code in codes for n in nodes)


def host_context(access: HostAccess) -> tuple[HostContext, list[BusinessNode]]:
    res = access.resource
    nodes = _path_nodes(res.node)
    env = next((n.code for n in reversed(nodes) if n.kind == NodeKind.ENV), None)
    ctx = HostContext(
        name=res.name, address=access.target_address, ip=res.ip, node_path=[n.name for n in nodes], env=env
    )
    return ctx, nodes


def variables_for(version: TemplateVersion, access: HostAccess, nodes: list[BusinessNode]) -> dict:
    """Version defaults → node overrides from 公司 down → the host's own override."""
    template: ConfigTemplate = version.template
    by_node = {
        o.node_id: o.values for o in TemplateVars.objects.filter(template=template, node_id__in=[n.pk for n in nodes])
    }
    host = TemplateVars.objects.filter(template=template, resource_id=access.resource_id).first()
    return merge(version.defaults, *(by_node.get(n.pk) for n in nodes), host.values if host else None)
