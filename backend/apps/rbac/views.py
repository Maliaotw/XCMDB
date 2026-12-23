import django_filters
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, generics, mixins, permissions, viewsets
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.audit import services as audit
from core.exceptions import Conflict

from . import services
from .drf import ScopedViewSetMixin
from .models import Permission, Role, RoleBinding
from .registry import CODES
from .serializers import (
    EffectivePermissionsSerializer,
    MyPermissionsSerializer,
    PermissionSerializer,
    RoleBindingSerializer,
    RoleSerializer,
)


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


class RoleViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """角色＝一組權限碼. 角色是全公司共用的，所以新增、修改、刪除要綁在公司節點的 `rbac.change`。

    - 內建角色（admin、ops、viewer）不能改也不能刪：每次部署都會依程式裡的定義重設。
    - 不能把自己沒有（在公司節點）的權限碼放進角色。
    - 還有人綁著的角色不能刪。
    """

    queryset = Role.objects.prefetch_related("permissions")
    serializer_class = RoleSerializer
    scope_field = None
    view_permission = "rbac.view"
    change_permission = "rbac.change"
    pagination_class = None
    audit_target_type = "role"

    def get_queryset(self):
        # Count only the bindings the reader can see (a 支付 admin mustn't learn about 會員's).
        scope = services.scope_for(self.request.user, "rbac.view")
        visible = Q() if scope.everything else (scope.q("bindings__node") if scope.paths else Q(pk__in=[]))
        return super().get_queryset().annotate(binding_count=Count("bindings", filter=visible, distinct=True))

    def _guard(self, serializer=None, instance=None):
        user = self.request.user
        if not services.has_on_node(user, "rbac.change", None):
            raise exceptions.PermissionDenied("角色是全公司共用的，只有綁在公司節點的人能改")
        if instance is not None and instance.builtin:
            raise exceptions.PermissionDenied("內建角色不能修改或刪除，請另外建一個自訂角色")
        if serializer is not None and "permissions" in serializer.validated_data:
            missing = sorted(
                p.code for p in serializer.validated_data["permissions"] if not services.has_on_node(user, p.code, None)
            )
            if missing:
                raise exceptions.PermissionDenied(f"你自己沒有這些權限，不能放進角色：{', '.join(missing)}")

    def _codes(self, role):
        return sorted(role.permissions.values_list("code", flat=True))

    def perform_create(self, serializer):
        self._guard(serializer)
        role = serializer.save(builtin=False)
        audit.record(
            self.request,
            audit.AuditAction.CREATE,
            target_type="role",
            target_id=role.pk,
            target_name=role.name,
            changes=[{"field": "permissions", "label": "權限碼", "old": None, "new": "、".join(self._codes(role))}],
        )

    def perform_update(self, serializer):
        role = serializer.instance
        self._guard(serializer, role)
        before_codes, before = self._codes(role), audit.snapshot(role)
        role = serializer.save()
        changes = audit.diff(before, audit.snapshot(role))
        after_codes = self._codes(role)
        if after_codes != before_codes:
            added, removed = sorted(set(after_codes) - set(before_codes)), sorted(set(before_codes) - set(after_codes))
            changes.append(
                {
                    "field": "permissions",
                    "label": "權限碼",
                    "old": "、".join(removed) or None,
                    "new": "、".join(added) or None,
                }
            )
        if changes:
            audit.record(
                self.request,
                audit.AuditAction.UPDATE,
                target_type="role",
                target_id=role.pk,
                target_name=role.name,
                changes=changes,
            )

    def perform_destroy(self, instance):
        self._guard(instance=instance)
        if instance.bindings.exists():
            raise Conflict("還有人綁著這個角色，先移除那些授權再刪")
        super().perform_destroy(instance)


class RoleBindingFilter(django_filters.FilterSet):
    # Plain numbers: model choice filters validate against the whole table (an existence oracle).
    user = django_filters.NumberFilter()
    group = django_filters.NumberFilter()
    role = django_filters.NumberFilter()
    node = django_filters.NumberFilter()

    class Meta:
        model = RoleBinding
        fields = ["user", "group", "role", "node"]


class RoleBindingViewSet(
    ScopedViewSetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """授權：使用者（或群組）× 角色 × 業務線節點. 只能在你有 `rbac.change` 的節點授權，而且只能授出你自己在那裡有的權限。"""

    queryset = RoleBinding.objects.select_related("user", "group", "role", "node").order_by("id")
    serializer_class = RoleBindingSerializer
    view_permission = "rbac.view"
    change_permission = "rbac.change"
    node_fields = ("node",)
    filterset_class = RoleBindingFilter
    audit_target_type = "rolebinding"

    def _missing(self, role, node):
        user = self.request.user
        return [c for c in role.permissions.values_list("code", flat=True) if not services.has_on_node(user, c, node)]

    def perform_destroy(self, instance):
        # Same rule as granting: you can only take away what you could have handed out.
        missing = self._missing(instance.role, instance.node)
        if missing:
            raise exceptions.PermissionDenied(f"這個授權含有你自己沒有的權限，不能移除：{', '.join(missing)}")
        super().perform_destroy(instance)

    def perform_create(self, serializer):
        node = serializer.validated_data["node"]
        role = serializer.validated_data["role"]
        user = self.request.user
        if not services.has_on_node(user, self.change_permission, node):
            raise exceptions.PermissionDenied("你不能在這個節點授權")
        # No privilege escalation: you can only hand out what you hold on that node.
        missing = self._missing(role, node)
        if missing:
            raise exceptions.PermissionDenied(f"你自己沒有這些權限，不能授予別人：{', '.join(missing)}")
        self.audited_save(serializer)


class CanViewRbac(permissions.BasePermission):
    message = "沒有檢視授權的權限"

    def has_permission(self, request, view):
        return services.has_any(request.user, "rbac.view")


class EffectivePermissionsView(generics.GenericAPIView):
    """某個使用者的有效權限：每個權限碼涵蓋哪些業務線，以及來自哪些授權.

    只顯示和你自己 `rbac.view` 範圍重疊的部分：管支付的人看不到同事在會員線有什麼權限。
    """

    permission_classes = [permissions.IsAuthenticated, CanViewRbac]
    serializer_class = EffectivePermissionsSerializer
    queryset = get_user_model().objects.filter(is_active=True)

    @extend_schema(operation_id="users_permissions", summary="使用者的有效權限（照你的範圍裁切）")
    def get(self, request, pk: int):
        target = self.get_object()
        mine = services.scope_for(request.user, "rbac.view")
        theirs = {code: services.scope_for(target, code).intersect(mine) for code in sorted(CODES)}
        bindings = services.scoped(
            RoleBinding.objects.filter(user=target).select_related("role", "node", "user", "group"),
            request.user,
            "rbac.view",
            "node",
        )
        data = {
            "user": target,
            "is_superuser": target.is_superuser and mine.everything,
            "scopes": services.summarize(theirs),
            "bindings": bindings,
        }
        return Response(EffectivePermissionsSerializer(data, context={"request": request}).data)
