"""Structure checks: rules that used to be reminders in docs, now enforced (pstack: Encode Lessons in Structure)."""

import pytest
from django.urls import get_resolver
from rest_framework import permissions

from apps.rbac.drf import ScopedViewSetMixin
from config.urls import router

from .test_scope import PLATFORM_ENDPOINTS, SCOPED_ENDPOINTS

# Endpoints with their own tests instead of the generic scope matrix.
COVERED_ELSEWHERE = {
    "business-nodes": "test_business_tree.py",
    "permissions": "test_scope.py::test_every_endpoint_requires_login",
    "roles": "test_scope.py::test_every_endpoint_requires_login",
    "role-bindings": "test_rbac.py",
    "collect-sources": "test_collect_scope.py",
    "jobs": "test_collect_scope.py",
    "changes": "test_collect_scope.py",
    "attribution-rules": "test_collect_scope.py",
    "audit-logs": "test_audit.py",
    "approvals": "test_vm_requests.py",
    "vm-requests": "test_vm_requests.py",
    "config-templates": "test_config.py",
    "config-vars": "test_config.py",
    "config-hosts": "test_config.py",
    "config-runs": "test_config.py",
    "agents": "test_agents.py",
}

PUBLIC_VIEWS = {"LoginView", "RefreshView", "LogoutView"}


@pytest.mark.parametrize(("prefix", "viewset", "basename"), router.registry)
def test_every_viewset_is_scoped(prefix, viewset, basename):
    assert issubclass(viewset, ScopedViewSetMixin), f"{viewset.__name__} must use ScopedViewSetMixin"


@pytest.mark.parametrize(("prefix", "viewset", "basename"), router.registry)
def test_every_viewset_is_in_the_scope_test_matrix(prefix, viewset, basename):
    if prefix in COVERED_ELSEWHERE:
        return
    if viewset.scope_field is None:
        assert prefix in PLATFORM_ENDPOINTS, f"add '{prefix}' to PLATFORM_ENDPOINTS in test_scope.py"
    else:
        assert prefix in SCOPED_ENDPOINTS, f"add '{prefix}' to SCOPED_ENDPOINTS in test_scope.py"


def _api_views():
    def walk(patterns):
        for p in patterns:
            if hasattr(p, "url_patterns"):
                yield from walk(p.url_patterns)
            else:
                yield p

    for pattern in walk(get_resolver().url_patterns):
        view_class = getattr(pattern.callback, "cls", None)
        if view_class is not None and view_class.__module__.startswith("apps."):
            yield view_class


@pytest.mark.parametrize("view_class", sorted(set(_api_views()), key=lambda c: c.__name__), ids=lambda c: c.__name__)
def test_only_auth_views_are_public(view_class):
    allow_any = any(p is permissions.AllowAny for p in getattr(view_class, "permission_classes", []))
    assert allow_any == (view_class.__name__ in PUBLIC_VIEWS)
