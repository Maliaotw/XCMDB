import django_filters
from django.db import IntegrityError, transaction
from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, mixins, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.inventory.models import Resource
from apps.org.models import BusinessNode
from apps.rbac import services as rbac
from apps.rbac.drf import ScopedPermission, ScopedViewSetMixin
from core.exceptions import Conflict

from . import services
from .inventory import host_context, hosts_under, needs_approval
from .models import ConfigRun, ConfigTemplate, HostAccess, RunMode, RunStatus, TemplateVars, TemplateVersion
from .serializers import (
    ConfigRunDetailSerializer,
    ConfigRunSerializer,
    ConfigTemplateSerializer,
    HostAccessSerializer,
    RerunSerializer,
    RunCreateSerializer,
    RunPreviewSerializer,
    TemplateVarsSerializer,
    TemplateVersionSerializer,
)


def visible_templates(user):
    """Line templates inside the caller's `config.view` scope, plus 平台共用 ones for anyone who has it."""
    scope = rbac.scope_for(user, "config.view")
    if scope.empty:
        return ConfigTemplate.objects.none()
    if scope.everything:  # (Q() | x) would collapse to x and hide every line template from the admin
        return ConfigTemplate.objects.all()
    return ConfigTemplate.objects.filter(scope.q("node") | Q(node__isnull=True))


# ---------------------------------------------------------------------------------- templates
class TemplatePermission(ScopedPermission):
    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return services.template_visible(request.user, obj)
        return super().has_object_permission(request, view, obj)


class ConfigTemplateViewSet(
    ScopedViewSetMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """配置模板. 平台共用模板（沒有業務線）每個有 `config.view` 的人都看得到、都能拿來下發到自己的範圍，
    只有綁在公司節點的 `config.edit` 能改；業務線模板只有那條線看得到。改內容＝出一個新版本，舊版本永遠留著。"""

    queryset = ConfigTemplate.objects.select_related("node")
    serializer_class = ConfigTemplateSerializer
    permission_classes = [permissions.IsAuthenticated, TemplatePermission]
    view_permission = "config.view"
    change_permission = "config.edit"
    action_permissions = {"versions": "config.view"}
    filterset_fields = ["kind", "node"]
    search_fields = ["name", "code", "description"]
    ordering = ["name", "id"]
    http_method_names = ["get", "post", "patch", "head", "options"]

    def get_queryset(self):
        return visible_templates(self.request.user).select_related("node").prefetch_related("versions")

    def _unique(self, save):
        try:
            with transaction.atomic():
                save()
        except IntegrityError as exc:
            if "template_code" in str(exc):
                raise Conflict("這個範圍已經有同代碼的模板") from exc
            raise

    def perform_create(self, serializer):
        self._unique(lambda: super(ConfigTemplateViewSet, self).perform_create(serializer))

    def perform_update(self, serializer):
        self._unique(lambda: super(ConfigTemplateViewSet, self).perform_update(serializer))

    def required_permission(self):
        if self.action == "versions" and self.request.method == "POST":
            return "config.edit"
        return super().required_permission()

    @extend_schema(methods=["GET"], responses={200: TemplateVersionSerializer(many=True)})
    @extend_schema(methods=["POST"], request=TemplateVersionSerializer, responses={201: TemplateVersionSerializer})
    @action(detail=True, methods=["get", "post"], pagination_class=None, filter_backends=[])
    def versions(self, request, pk=None):
        """GET：所有版本（新的在前）。POST：出一個新版本（要該業務線的 `config.edit`）。"""
        template = self.get_object()
        if request.method == "GET":
            rows = template.versions.select_related("created_by").order_by("-number")
            return Response(TemplateVersionSerializer(rows, many=True).data)
        if not rbac.has_on_node(request.user, "config.edit", template.node):
            raise exceptions.PermissionDenied("你不能改這個模板")
        body = TemplateVersionSerializer(data=request.data, context={"template": template, "request": request})
        body.is_valid(raise_exception=True)
        version = services.new_version(template, request.user, request, **body.validated_data)
        return Response(TemplateVersionSerializer(version).data, status=status.HTTP_201_CREATED)


# ---------------------------------------------------------------------------------- variables
class VarsPermission(permissions.BasePermission):
    message = "沒有這個操作的權限"

    def has_permission(self, request, view):
        code = "config.view" if request.method in permissions.SAFE_METHODS else "config.edit"
        return rbac.has_any(request.user, code)

    def has_object_permission(self, request, view, obj):
        node = obj.node if obj.node_id else obj.resource.node
        code = "config.view" if request.method in permissions.SAFE_METHODS else "config.edit"
        return rbac.has_on_node(request.user, code, node)


class TemplateVarsFilter(django_filters.FilterSet):
    template = django_filters.NumberFilter()

    class Meta:
        model = TemplateVars
        fields = ["template"]


class TemplateVarsViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """變數覆蓋：模板預設值 → 公司 → 業務線 → 服務 → 環境 → 主機，越後面越優先。
    看要 `config.view`、改要該節點（或該主機所在節點）的 `config.edit`。"""

    queryset = TemplateVars.objects.select_related("template", "node", "resource__node")
    serializer_class = TemplateVarsSerializer
    permission_classes = [permissions.IsAuthenticated, VarsPermission]
    scope_field = None  # two possible anchors (node or host): checked by VarsPermission and below
    view_permission = "config.view"
    change_permission = "config.edit"
    filterset_class = TemplateVarsFilter
    ordering = ["template", "node__path", "resource__name", "id"]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        scope = rbac.scope_for(self.request.user, "config.view")
        return (
            super()
            .get_queryset()
            .filter(template__in=visible_templates(self.request.user))
            .filter(scope.q("node") | scope.q("resource__node"))
        )

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        fields = getattr(serializer, "fields", None)
        if fields:
            user = self.request.user
            fields["template"].queryset = visible_templates(user)
            fields["node"].queryset = BusinessNode.objects.filter(rbac.scope_for(user, "config.view").q(""))
            fields["resource"].queryset = Resource.objects.filter(rbac.scope_for(user, "resource.view").q("node"))
        return serializer

    def _check(self, serializer):
        data = {
            **(
                {"node": serializer.instance.node, "resource": serializer.instance.resource}
                if serializer.instance
                else {}
            ),
            **serializer.validated_data,
        }
        node = data.get("node") or (data["resource"].node if data.get("resource") else None)
        if not rbac.has_on_node(self.request.user, "config.edit", node):
            raise exceptions.PermissionDenied("你不能在這個範圍設定變數")

    def _save(self, serializer):
        self._check(serializer)
        try:
            with transaction.atomic():
                self.audited_save(serializer)
        except IntegrityError as exc:
            raise Conflict("這個模板在這個節點或主機已經有變數覆蓋，請直接修改那一筆") from exc

    def perform_create(self, serializer):
        self._save(serializer)

    def perform_update(self, serializer):
        self._save(serializer)

    def scope_node_of(self, obj):
        return obj.node if obj.node_id else obj.resource.node


# ---------------------------------------------------------------------------------- hosts
class HostAccessFilter(django_filters.FilterSet):
    node = django_filters.NumberFilter(method="filter_node", label="這個節點底下")
    enabled = django_filters.BooleanFilter()

    class Meta:
        model = HostAccess
        fields = ["node", "enabled"]

    def filter_node(self, qs, _name, value):
        node = BusinessNode.objects.filter(pk=value).first()
        return qs.filter(resource__node__path__startswith=node.path) if node else qs.none()


class HostAccessViewSet(ScopedViewSetMixin, viewsets.ModelViewSet):
    """可下發主機：哪些主機能被配置下發，用什麼帳號和埠連 SSH。金鑰在 worker 上，不進資料庫。"""

    queryset = HostAccess.objects.select_related("resource__node")
    serializer_class = HostAccessSerializer
    scope_field = "resource__node"
    view_permission = "config.view"
    change_permission = "config.edit"
    filterset_class = HostAccessFilter
    search_fields = ["resource__name", "address"]
    ordering = ["resource__name", "id"]

    def get_serializer(self, *args, **kwargs):
        serializer = super().get_serializer(*args, **kwargs)
        field = getattr(serializer, "fields", {}).get("resource")
        if field is not None and not field.read_only:
            field.queryset = Resource.objects.filter(rbac.scope_for(self.request.user, "resource.view").q("node"))
        return serializer

    def _check_address(self, serializer):
        """A custom address is a way to reach *any* machine with the push key: only 公司-level
        `config.edit` may set one. Everyone else connects to the host's own IP from the CMDB."""
        address = serializer.validated_data.get("address")
        if address is None:
            return
        resource = serializer.validated_data.get("resource") or serializer.instance.resource
        if address and address != (resource.ip or "") and not rbac.has_on_node(self.request.user, "config.edit", None):
            raise exceptions.PermissionDenied("只有公司層級的配置管理者能設定自訂連線位址；留空會用主機在 CMDB 裡的 IP")

    def perform_create(self, serializer):
        node = serializer.validated_data["resource"].node
        if not rbac.has_on_node(self.request.user, "config.edit", node):
            raise exceptions.PermissionDenied("你不能登記這台主機")
        self._check_address(serializer)
        try:
            with transaction.atomic():
                self.audited_save(serializer)
        except IntegrityError as exc:
            raise Conflict("這台主機已經登記過了") from exc

    def perform_update(self, serializer):
        self._check_address(serializer)
        super().perform_update(serializer)

    def audit_type(self, obj):
        return "hostaccess"


# ---------------------------------------------------------------------------------- runs
class ConfigRunFilter(django_filters.FilterSet):
    status = django_filters.MultipleChoiceFilter(choices=RunStatus.choices)
    mode = django_filters.ChoiceFilter(choices=RunMode.choices)
    template = django_filters.NumberFilter(field_name="version__template")
    node = django_filters.NumberFilter()

    class Meta:
        model = ConfigRun
        fields = ["status", "mode", "template", "node"]


class ConfigRunViewSet(ScopedViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """下發任務：選模板版本和目標業務線 → dry-run 看每台的差異 → 正式下發（目標含 prod 要審批）→ 逐台結果。
    重跑：只跑失敗的主機，或換成舊版本（＝回滾）。看要 `config.view`；建立、重跑、取消要目標節點的 `config.push`。"""

    queryset = ConfigRun.objects.select_related(
        "version__template", "node", "requested_by", "approval__decided_by"
    ).prefetch_related("hosts")
    serializer_class = ConfigRunSerializer
    view_permission = "config.view"
    change_permission = "config.push"
    action_permissions = {
        "create": "config.push",
        "preview": "config.push",
        "rerun": "config.push",
        "cancel": "config.push",
    }
    filterset_class = ConfigRunFilter
    ordering = ["-created_at", "-id"]

    def get_serializer_class(self):
        return ConfigRunDetailSerializer if self.action == "retrieve" else ConfigRunSerializer

    def _create_body(self, request):
        body = RunCreateSerializer(data=request.data)
        user = request.user
        body.fields["node"].queryset = BusinessNode.objects.filter(rbac.scope_for(user, "config.push").q(""))
        body.fields["version"].queryset = TemplateVersion.objects.filter(
            template__in=visible_templates(user)
        ).select_related("template__node")
        body.is_valid(raise_exception=True)
        return body.validated_data

    def _reply(self, run, code=status.HTTP_200_OK):
        return Response(ConfigRunDetailSerializer(self.get_queryset().get(pk=run.pk)).data, status=code)

    @extend_schema(request=RunCreateSerializer, responses={201: ConfigRunDetailSerializer})
    def create(self, request):
        """建立下發任務. dry-run 立刻排隊；正式下發的目標含 prod 環境就先送審批。"""
        data = self._create_body(request)
        run = services.create_run(
            version=data["version"],
            node=data["node"],
            mode=data["mode"],
            user=request.user,
            request=request,
            resource_ids=data.get("resources"),
            tags=data.get("tags") or None,
        )
        return self._reply(run, status.HTTP_201_CREATED)

    @extend_schema(request=RunCreateSerializer, responses={200: RunPreviewSerializer})
    @action(detail=False, methods=["post"])
    def preview(self, request):
        """先看會下發到哪幾台、要不要審批（不建立任何東西）."""
        data = self._create_body(request)
        services.check_target(data["version"], data["node"], request.user)
        hosts = hosts_under(data["node"], resource_ids=data.get("resources"), tags=data.get("tags") or None)
        prod = any(needs_approval(host_context(a)[1]) for a in hosts)
        return Response(
            {
                "host_count": len(hosts),
                "hosts": [a.resource.name for a in hosts],
                "needs_approval": data["mode"] == RunMode.APPLY and prod,
            }
        )

    @extend_schema(request=RerunSerializer, responses={201: ConfigRunDetailSerializer})
    @action(detail=True, methods=["post"])
    def rerun(self, request, pk=None):
        """重跑：預設只重跑失敗或連不上的主機；帶 version 就換成那個版本（舊版＝回滾）."""
        run = self.get_object()
        body = RerunSerializer(data=request.data)
        body.fields["version"].queryset = TemplateVersion.objects.filter(template_id=run.version.template_id)
        body.is_valid(raise_exception=True)
        new = services.rerun(
            run,
            request.user,
            only_failed=body.validated_data["only_failed"],
            version=body.validated_data.get("version"),
            request=request,
        )
        return self._reply(new, status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={201: ConfigRunDetailSerializer})
    @action(detail=True, methods=["post"])
    def promote(self, request, pk=None):
        """dry-run 看過沒問題 → 用同一個版本、同一批主機正式下發."""
        run = self.get_object()
        if run.mode != RunMode.CHECK:
            raise Conflict("只有 dry-run 能轉成正式下發")
        if not services.rbac.has_on_node(request.user, "config.push", run.node):
            raise exceptions.PermissionDenied("你不能對這個業務線下發配置")
        new = services.rerun(run, request.user, only_failed=False, mode=RunMode.APPLY, request=request)
        return self._reply(new, status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: ConfigRunDetailSerializer})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """取消待核准或排隊中的任務（執行中的不能取消）."""
        return self._reply(services.cancel(self.get_object(), request.user, request))
