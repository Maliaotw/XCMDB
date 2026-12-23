"""Regressions for the findings of the phase-1 adversarial review (docs/acceptance/phase-1.md).

Each test was a failing repro before its fix.
"""

import threading

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import LoginLog
from apps.inventory.models import Resource
from apps.org.models import BusinessNode, NodeKind
from apps.rbac.models import Role, RoleBinding

from .conftest import PASSWORD, bind

pytestmark = pytest.mark.django_db

COOKIE = settings.REFRESH_COOKIE_NAME


# --- scope leaks ---------------------------------------------------------------------------


def test_chain_masks_an_out_of_scope_host_server(world, api):
    chain = api(world.users.ops_pay).get(f"/api/v1/resources/{world.pay_vm.pk}").json()["chain"]
    device = next(h for h in chain if h["type"] == "device")
    assert device["name"] != "esxi-1" and device["id"] is None and device["resource_id"] is None


def test_hypervisor_list_hides_out_of_scope_server_id(world, api):
    [hv] = api(world.users.ops_pay).get("/api/v1/hypervisors").json()["results"]
    assert hv["device"] is None
    [hv] = api(world.users.admin).get("/api/v1/hypervisors").json()["results"]
    assert hv["device"] == world.esxi.pk


def test_creating_under_an_out_of_scope_node_looks_like_a_missing_node(world, api, django_user_model):
    line_admin = bind(django_user_model.objects.create_user("adm_pay", password="x"), "admin", world.pay)
    client = api(line_admin)
    viewer = Role.objects.get(code="viewer").pk
    for url, body in [
        ("/api/v1/business-nodes", {"name": "x", "code": "x", "kind": "service", "parent": "{id}"}),
        ("/api/v1/role-bindings", {"user": line_admin.pk, "role": viewer, "node": "{id}"}),
    ]:
        hidden = client.post(url, {k: (world.member.pk if v == "{id}" else v) for k, v in body.items()})
        missing = client.post(url, {k: (999999 if v == "{id}" else v) for k, v in body.items()})
        assert hidden.status_code == missing.status_code == 400, url
        assert "Member" not in str(hidden.json())


def test_users_list_needs_some_scope(world, api):
    assert api(world.users.nobody).get("/api/v1/users").status_code == 403
    assert api(world.users.ops_pay).get("/api/v1/users").status_code == 200


# --- data integrity --------------------------------------------------------------------------


def test_child_path_follows_a_parent_moved_after_it_was_loaded(world):
    stale_parent = BusinessNode.objects.get(pk=world.member_api.pk)
    world.member_api.parent = world.pay
    world.member_api.save()
    child = BusinessNode.objects.get(pk=world.pay_stg.pk)
    child.parent = stale_parent
    child.code = "staging2"
    child.save()
    child.refresh_from_db()
    assert child.path.startswith(BusinessNode.objects.get(pk=world.member_api.pk).path)


def test_node_with_role_bindings_cannot_be_deleted(world, api):
    empty = BusinessNode.objects.create(name="dev", code="dev", kind=NodeKind.ENV, parent=world.member_api)
    RoleBinding.objects.create(user=world.users.nobody, role=Role.objects.get(code="viewer"), node=empty)
    assert api(world.users.admin).delete(f"/api/v1/business-nodes/{empty.pk}").status_code == 409
    assert RoleBinding.objects.filter(user=world.users.nobody).count() == 1


def test_tags_must_be_an_object(world, api):
    res = api(world.users.admin).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"tags": [1, 2]})
    assert res.status_code == 400


def test_seed_skips_when_only_part_of_the_data_exists(capsys):
    call_command("seed_demo")
    Resource.objects.all().delete()
    call_command("seed_demo")
    assert "略過" in capsys.readouterr().out


# --- auth and error contract ---------------------------------------------------------------


def test_login_log_ignores_forwarded_for_without_a_trusted_proxy(world):
    APIClient().post(
        "/api/v1/auth/login",
        {"username": "ops_pay", "password": PASSWORD},
        format="json",
        HTTP_X_FORWARDED_FOR="6.6.6.6",
        REMOTE_ADDR="10.0.0.7",
    )
    assert LoginLog.objects.get(username="ops_pay").ip == "10.0.0.7"


def test_login_log_uses_forwarded_for_behind_one_proxy(world):
    with override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}):
        APIClient().post(
            "/api/v1/auth/login",
            {"username": "ops_pay", "password": PASSWORD},
            format="json",
            HTTP_X_FORWARDED_FOR="203.0.113.9",
            REMOTE_ADDR="172.18.0.4",
        )
    assert LoginLog.objects.get(username="ops_pay").ip == "203.0.113.9"


@pytest.mark.django_db(transaction=True)
def test_concurrent_refreshes_with_one_token_only_one_wins(world):
    client = APIClient()
    client.post("/api/v1/auth/login", {"username": "ops_pay", "password": PASSWORD}, format="json")
    token = client.cookies[COOKIE].value
    barrier = threading.Barrier(4)
    codes: list[int] = []

    def worker():
        try:
            c = APIClient()
            c.cookies[COOKIE] = token
            barrier.wait()
            codes.append(c.post("/api/v1/auth/refresh").status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 401, 401, 401]


def test_unknown_api_path_is_a_problem_document(db):
    res = APIClient().get("/api/v1/does-not-exist")
    assert res.status_code == 404
    assert res["Content-Type"].startswith("application/problem+json")


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"data": "{bad", "content_type": "application/json"}, 400),
        ({"data": "x", "content_type": "text/plain"}, 415),
    ],
)
def test_framework_errors_are_in_chinese(db, kwargs, status):
    res = APIClient().post("/api/v1/auth/login", **kwargs)
    assert res.status_code == status
    detail = res.json()["detail"]
    assert detail and not any(word in detail for word in ("JSON parse", "Unsupported", "Could not"))
