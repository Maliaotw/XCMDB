from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, mixins, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .drf import ScopedViewSetMixin
from .models import Permission, Role, RoleBinding
from .serializers import MyPermissionsSerializer, PermissionSerializer, RoleBindingSerializer, RoleSerializer


class MyPermissionsView(APIView):
    @extend_schema(operation_id="me_permissions", responses=MyPermissionsSerializer, summary="我的權限碼與業務線範圍")
    def get(self, request):
        scopes = services.grants_summary(request.user)
        return Response({"is_superuser": request.user.is_superuser, "codes": sorted(scopes), "scopes": scopes})


class PermissionViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Permission.objects.all()
    serializer_class = PermissionSerializer
    scope_field = None
    view_permission = "rbac.view"
    pagination_class = None
    lookup_field = "code"


class RoleViewSet(ScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Roles are built-in in phase 1; the editor comes with the 權限管理介面 in phase 3."""

    queryset = Role.objects.prefetch_related("permissions")
    serializer_class = RoleSerializer
    scope_field = None
    view_permission = "rbac.view"
    pagination_class = None


class RoleBindingViewSet(
    ScopedViewSetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    queryset = RoleBinding.objects.select_related("user", "group", "role", "node")
    serializer_class = RoleBindingSerializer
    view_permission = "rbac.view"
    change_permission = "rbac.change"
    node_fields = ("node",)
    filterset_fields = ["user", "group", "role", "node"]

    def perform_create(self, serializer):
        node = serializer.validated_data["node"]
        role = serializer.validated_data["role"]
        user = self.request.user
        if not services.has_on_node(user, self.change_permission, node):
            raise exceptions.PermissionDenied("你不能在這個節點授權")
        # No privilege escalation: you can only hand out what you hold on that node.
        missing = [
            c for c in role.permissions.values_list("code", flat=True) if not services.has_on_node(user, c, node)
        ]
        if missing:
            raise exceptions.PermissionDenied(f"你自己沒有這些權限，不能授予別人：{', '.join(missing)}")
        serializer.save()
