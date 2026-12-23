from django.db.models import Count
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.inventory.models import Resource
from apps.rbac import services
from apps.rbac.drf import ScopedViewSetMixin

from .models import BusinessNode
from .serializers import BusinessNodeSerializer, BusinessTreeSerializer


def build_tree(user) -> dict:
    inside, context_only = services.visible_node_ids(user, "business.view")
    ids = inside | context_only
    nodes = list(BusinessNode.objects.filter(pk__in=ids).order_by("depth", "sort", "name"))

    counts: dict[int, int] = {}
    resource_scope = services.scope_for(user, "resource.view")
    visible_resources = Resource.objects.filter(resource_scope.q("node"))
    for row in visible_resources.exclude(node=None).values("node").annotate(n=Count("id")):
        counts[row["node"]] = row["n"]

    by_id = {}
    for n in nodes:
        by_id[n.pk] = {
            "id": n.pk,
            "name": n.name,
            "code": n.code,
            "kind": n.kind,
            "parent": n.parent_id,
            "accessible": n.pk in inside,
            "resource_count": 0,
            "children": [],
            "_path": n.path,
        }
    # roll counts up to every ancestor that is in the tree
    for node_id, n in counts.items():
        node = by_id.get(node_id)
        if node is None:
            continue
        for part in node["_path"].strip("/").split("/"):
            anc = by_id.get(int(part))
            if anc is not None:
                anc["resource_count"] += n

    roots = []
    for item in by_id.values():
        parent = by_id.get(item["parent"]) if item["parent"] else None
        (parent["children"] if parent else roots).append(item)
    for item in by_id.values():
        item.pop("_path")

    unassigned = None
    if resource_scope.everything:
        unassigned = Resource.objects.filter(node=None).count()
    return {"nodes": roots, "unassigned_count": unassigned}


class BusinessNodeViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """業務線節點. Changing a node needs `business.change` on it; creating needs it on the parent."""

    queryset = BusinessNode.objects.select_related("owner")
    serializer_class = BusinessNodeSerializer
    scope_field = ""
    node_fields = ("parent",)
    view_permission = "business.view"
    change_permission = "business.change"
    filterset_fields = ["kind", "parent"]
    search_fields = ["name", "code"]
    ordering_fields = ["path", "name", "sort"]

    def perform_create(self, serializer):
        parent = serializer.validated_data.get("parent")
        if not services.has_on_node(self.request.user, self.change_permission, parent):
            raise exceptions.PermissionDenied("你不能在這個節點底下新增")
        self.audited_save(serializer)

    def perform_update(self, serializer):
        if "parent" in serializer.validated_data:
            parent = serializer.validated_data["parent"]
            if parent != serializer.instance.parent and not services.has_on_node(
                self.request.user, self.change_permission, parent
            ):
                raise exceptions.PermissionDenied("你不能把節點移到那裡")
        self.audited_save(serializer)

    @extend_schema(operation_id="business_nodes_tree", responses=BusinessTreeSerializer, summary="業務線樹（含資源數）")
    @action(detail=False, methods=["get"], pagination_class=None, filter_backends=[])
    def tree(self, request):
        return Response(build_tree(request.user))
