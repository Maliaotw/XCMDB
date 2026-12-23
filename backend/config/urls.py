from pathlib import Path

from django.conf import settings
from django.contrib import admin
from django.db import connection
from django.http import FileResponse, Http404, JsonResponse
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from apps.accounts.views import (
    LoginView,
    LogoutView,
    MeView,
    MyTokenDetailView,
    MyTokenListView,
    RefreshView,
    UserListView,
)
from apps.agents.views import AgentReportView, AgentViewSet
from apps.approvals.views import ApprovalRequestViewSet
from apps.assets.views import DeviceViewSet, IDCViewSet, RackViewSet
from apps.audit.views import AuditLogViewSet, TimelineView
from apps.cloud.views import CloudAccountViewSet, CloudDatabaseViewSet, CloudInstanceViewSet
from apps.collect.views import AttributionRuleViewSet, ChangeRecordViewSet, CollectSourceViewSet, JobViewSet
from apps.configmgmt.views import ConfigRunViewSet, ConfigTemplateViewSet, HostAccessViewSet, TemplateVarsViewSet
from apps.dashboard.views import DashboardSummaryView
from apps.inventory.views import ResourceViewSet
from apps.org.views import BusinessNodeViewSet
from apps.provision.views import VMRequestViewSet
from apps.rbac.views import (
    EffectivePermissionsView,
    MyPermissionsView,
    PermissionViewSet,
    RoleBindingViewSet,
    RoleViewSet,
)
from apps.topology.views import TopologyView
from apps.virtualization.views import ClusterViewSet, HypervisorViewSet, VCenterViewSet, VirtualMachineViewSet
from core.exceptions import api_not_found

router = DefaultRouter(trailing_slash=False)
router.include_root_view = False
router.register("business-nodes", BusinessNodeViewSet, basename="business-node")
router.register("resources", ResourceViewSet, basename="resource")
router.register("idcs", IDCViewSet, basename="idc")
router.register("racks", RackViewSet, basename="rack")
router.register("devices", DeviceViewSet, basename="device")
router.register("vcenters", VCenterViewSet, basename="vcenter")
router.register("clusters", ClusterViewSet, basename="cluster")
router.register("hypervisors", HypervisorViewSet, basename="hypervisor")
router.register("vms", VirtualMachineViewSet, basename="vm")
router.register("cloud-accounts", CloudAccountViewSet, basename="cloud-account")
router.register("cloud-instances", CloudInstanceViewSet, basename="cloud-instance")
router.register("cloud-databases", CloudDatabaseViewSet, basename="cloud-database")
router.register("collect-sources", CollectSourceViewSet, basename="collect-source")
router.register("jobs", JobViewSet, basename="job")
router.register("changes", ChangeRecordViewSet, basename="change")
router.register("attribution-rules", AttributionRuleViewSet, basename="attribution-rule")
router.register("permissions", PermissionViewSet, basename="permission")
router.register("roles", RoleViewSet, basename="role")
router.register("role-bindings", RoleBindingViewSet, basename="role-binding")
router.register("audit-logs", AuditLogViewSet, basename="audit-log")
router.register("approvals", ApprovalRequestViewSet, basename="approval")
router.register("vm-requests", VMRequestViewSet, basename="vm-request")
router.register("config-templates", ConfigTemplateViewSet, basename="config-template")
router.register("config-vars", TemplateVarsViewSet, basename="config-var")
router.register("config-hosts", HostAccessViewSet, basename="config-host")
router.register("config-runs", ConfigRunViewSet, basename="config-run")
router.register("agents", AgentViewSet, basename="agent")

api_v1 = [
    path("auth/login", LoginView.as_view(), name="auth-login"),
    path("auth/refresh", RefreshView.as_view(), name="auth-refresh"),
    path("auth/logout", LogoutView.as_view(), name="auth-logout"),
    path("me", MeView.as_view(), name="me"),
    path("me/permissions", MyPermissionsView.as_view(), name="me-permissions"),
    path("me/tokens", MyTokenListView.as_view(), name="me-tokens"),
    path("me/tokens/<int:pk>", MyTokenDetailView.as_view(), name="me-token"),
    path("users", UserListView.as_view(), name="users"),
    path("users/<int:pk>/permissions", EffectivePermissionsView.as_view(), name="user-permissions"),
    path("timeline", TimelineView.as_view(), name="timeline"),
    path("dashboard/summary", DashboardSummaryView.as_view(), name="dashboard-summary"),
    path("agent/report", AgentReportView.as_view(), name="agent-report"),
    path("topology/<str:view>", TopologyView.as_view(), name="topology"),
    path("", include(router.urls)),
]


def healthz(_request):
    return JsonResponse({"status": "ok"})


def readyz(_request):
    """Ready = the database answers. The demo adds when its data was last reset (no auth, no secrets)."""
    with connection.cursor() as cur:
        cur.execute("SELECT 1")
    body = {"status": "ok", "demo": settings.DEMO_LITE}
    if settings.DEMO_LITE:
        from apps.demo.models import DemoState

        state = DemoState.objects.filter(pk=1).first()
        body["last_reset_at"] = state.last_reset_at.isoformat() if state and state.last_reset_at else None
    return JsonResponse(body)


def spa_index(_request):
    """Any path that isn't the API: the SPA's index.html (Vue Router takes it from there)."""
    index = Path(settings.DEMO_SPA_DIR) / "index.html"
    if not index.is_file():
        raise Http404
    response = FileResponse(index.open("rb"), content_type="text/html; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    return response


urlpatterns = [
    path("api/v1/", include(api_v1)),
    path("api/schema", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger"),
    path("api/healthz", healthz),
    path("api/readyz", readyz),
    re_path(r"^api/", api_not_found),
]
# The public demo has no staff accounts; leave the admin site out of it altogether.
if not settings.DEMO_LITE:
    urlpatterns.append(path("admin/", admin.site.urls))
if settings.DEMO_SPA_DIR:
    urlpatterns.append(re_path(r"^(?!api/|admin/|static/).*$", spa_index))
