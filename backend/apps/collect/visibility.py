"""What a user may see of collect metadata that rides along on rows they *can* see.

A resource in your line may have been collected by a platform source you can't open, and a
change record may name the line a resource came from. Names are shown only when you could open
the thing they name; otherwise the API says 「（範圍外）」.
"""

from __future__ import annotations

from apps.rbac import services

HIDDEN = "（範圍外）"


def visible_source_ids(request) -> set[int]:
    cache = getattr(request, "_xcmdb_visible_sources", None)
    if cache is None:
        from .models import CollectSource

        qs = services.scoped(CollectSource.objects.all(), request.user, "job.view", "node")
        cache = request._xcmdb_visible_sources = set(qs.values_list("pk", flat=True))
    return cache


def source_name(request, source) -> str | None:
    if source is None:
        return None
    if request is None or source.pk in visible_source_ids(request):
        return source.name
    return HIDDEN


def can_see_node(request, node_id: int | None) -> bool:
    if request is None:
        return True
    cache = getattr(request, "_xcmdb_visible_nodes", None)
    if cache is None:
        inside, _ancestors = services.visible_node_ids(request.user, "business.view")
        cache = request._xcmdb_visible_nodes = inside
    return node_id in cache


def line_owned_hidden(user, model_field: str):
    """Ids of platform objects (cloud accounts, vCenters) created by a business line's source the
    user can't see. Those carry that line's names (VPCs, clusters) and must not show up for others."""
    from .models import CollectSource

    scope = services.scope_for(user, "resource.view")
    if scope.everything:
        return []
    owned = CollectSource.objects.filter(node__isnull=False, **{f"{model_field}__isnull": False})
    return owned.exclude(scope.q("node")).values_list(model_field, flat=True)
