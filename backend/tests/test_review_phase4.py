# ruff: noqa: F811  (pytest fixtures imported from test_config are re-bound as arguments)
"""Findings of the phase-4 adversarial review, kept as tests (each failed before its fix)."""

import threading
import time

import pytest
from django.core.management import call_command
from django.db import connection

from apps.configmgmt import runner
from apps.configmgmt.models import ConfigRun, ConfigTemplate, HostAccess, TemplateKind, TemplateVars, TemplateVersion
from apps.configmgmt.rendering import HostContext, RenderError, render_isolated
from apps.rbac.models import Role, RoleBinding

from .conftest import bind
from .test_config import cfg, created, detail, hosts, push, sent, sim, work  # noqa: F401

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------------- scope (rev1, rev3)
def test_line_editor_cannot_point_a_host_record_at_another_machine(world, api, cfg):
    """rev1 F1 / rev3 #1: a custom address is a way to reach any machine with the push key."""
    access = HostAccess.objects.get(resource=world.pay_vm)
    for address in ("10.0.1.1", "127.0.0.1", "localhost"):
        res = api(world.users.ops_pay).patch(f"/api/v1/config-hosts/{access.pk}", {"address": address}, format="json")
        assert res.status_code == 403, address
    res = api(world.users.ops_member_stg).post(
        "/api/v1/config-hosts", {"resource": world.esxi.pk, "address": "10.0.0.1"}, format="json"
    )
    assert res.status_code == 403
    # the platform admin may (a management network), and the line can still register a host by its own IP
    assert (
        api(world.users.admin)
        .patch(f"/api/v1/config-hosts/{access.pk}", {"address": "mgmt-1"}, format="json")
        .status_code
        == 200
    )
    world.esxi.ip = "10.9.9.9"
    world.esxi.save()
    res = api(world.users.ops_member_stg).post("/api/v1/config-hosts", {"resource": world.esxi.pk}, format="json")
    assert res.status_code == 201


def test_host_whose_ip_equals_another_lines_host_is_not_pushed(world, api, cfg, sent, sim):
    """Even without a custom address, a resource IP copied from another line's host is refused at run time."""
    HostAccess.objects.filter(resource=world.pay_vm).update(address="")
    world.pay_vm.ip = "10.0.1.1"  # member-vm's address
    world.pay_vm.save()
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg, "apply"))
    work(sent)
    h = hosts(detail(api, world.users.ops_pay, run["id"]))["pay-vm"]
    assert h["status"] == "failed" and "其他業務線" in h["message"] and sim.FILES == {}


def test_connection_changed_after_the_run_was_created_is_not_used(world, api, cfg, sent, sim):
    """rev1 F2: the approver approves the hosts the run shows; a later edit can't redirect it."""
    ops, admin = world.users.ops_pay, world.users.admin
    run = created(push(api, ops, cfg.v1, world.pay_prod, "apply"))
    HostAccess.objects.filter(resource=world.pay_srv).update(port=2222)
    api(admin).post(f"/api/v1/approvals/{run['approval']}/approve", {})
    work(sent)
    h = hosts(detail(api, ops, run["id"]))
    assert h["pay-srv"]["status"] == "failed" and "改過" in h["pay-srv"]["message"]
    assert h["pay-ec2"]["status"] == "changed"


def test_host_moved_to_another_line_after_creation_is_not_pushed(world, api, cfg, sent, sim):
    """rev2 #1."""
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    world.pay_srv.node = world.member_prod
    world.pay_srv.save()
    api(world.users.admin).post(f"/api/v1/approvals/{run['approval']}/approve", {})
    work(sent)
    h = hosts(detail(api, world.users.ops_pay, run["id"]))
    assert h["pay-srv"]["status"] == "failed" and "不在下發的業務線" in h["pay-srv"]["message"]
    assert ("10.0.0.1", "/etc/nginx/app.conf") not in sim.FILES


def test_host_moved_into_prod_while_queued_is_not_pushed_without_approval(world, api, cfg, sent, sim):
    """rev2 #2."""
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay, "apply", resources=[world.pay_vm.pk]))
    assert run["status"] == "queued"  # staging only: no 審批
    world.pay_vm.node = world.pay_prod
    world.pay_vm.save()
    work(sent)
    h = detail(api, world.users.ops_pay, run["id"])["hosts"][0]
    assert h["status"] == "failed" and "沒有經過審批" in h["message"] and sim.FILES == {}


def test_template_codes_are_per_owner_not_an_oracle(world, api, cfg):
    """rev1 F3: member may reuse a code that only pay's invisible template has."""
    res = api(world.users.ops_member_stg).post(
        "/api/v1/config-templates",
        {"name": "x", "code": "pay-only", "kind": "file", "node": world.member_stg.pk},
        format="json",
    )
    assert res.status_code == 201
    res = api(world.users.ops_pay).post(
        "/api/v1/config-templates",
        {"name": "x", "code": "pay-only", "kind": "file", "node": world.pay.pk},
        format="json",
    )
    assert res.status_code == 409  # own line: a real clash


def test_preview_refuses_what_create_refuses(world, api, cfg):
    """rev1 F4: a line template outside its line."""
    res = api(world.users.admin).post(
        "/api/v1/config-runs/preview", {"version": cfg.pv1.pk, "node": world.member.pk, "mode": "check"}, format="json"
    )
    assert res.status_code == 400 and "只能下發到它底下" in str(res.json())


def test_approver_of_a_push_must_be_able_to_open_it(world, api, cfg, sent, django_user_model):
    """rev1 design note: approval.decide alone isn't enough to approve what you can't read."""
    from apps.rbac.models import Permission

    role = Role.objects.create(code="approver", name="只審批")
    role.permissions.set(Permission.objects.filter(code__in=["request.view", "approval.decide"]))
    approver = django_user_model.objects.create_user(username="approver", password="x")
    RoleBinding.objects.create(user=approver, role=role, node=world.pay)
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    row = next(a for a in api(approver).get("/api/v1/approvals").json()["results"] if a["id"] == run["approval"])
    assert row["can_decide"] is False
    assert api(approver).post(f"/api/v1/approvals/{run['approval']}/approve", {}).status_code == 403
    bind(approver, "viewer", world.pay)  # now config.view too
    approver = django_user_model.objects.get(pk=approver.pk)  # grants are cached per user object
    assert api(approver).post(f"/api/v1/approvals/{run['approval']}/approve", {}).status_code == 200


# ---------------------------------------------------------------------------------- what a template can do (rev3)
def test_template_can_only_write_inside_allowed_directories(world, api, cfg, sent, sim):
    """rev3 #2: a dry-run diff of /etc/shadow would hand its contents to every config.view holder."""
    t = ConfigTemplate.objects.create(name="t", code="t", node=world.pay)
    url = f"/api/v1/config-templates/{t.pk}/versions"
    for dest in (
        "/etc/shadow",
        "/root/.ssh/authorized_keys",
        "/etc/cron.d/x",
        "/etc/ssh/ssh_host_ed25519_key",
        "/etc/nginx/",
    ):
        res = api(world.users.ops_pay).post(url, {"content": "x\n", "dest": dest}, format="json")
        assert res.status_code == 400 and "dest" in res.json()["errors"], dest
    # a version written behind the API's back is refused by the worker too
    v = TemplateVersion.objects.create(template=t, number=9, content="x\n", dest="/etc/shadow")
    assert push(api, world.users.ops_pay, v, world.pay_stg).status_code == 400
    run = ConfigRun.objects.create(version=v, node=world.pay_stg, mode="check", requested_by=world.users.ops_pay)
    run.hosts.create(resource=world.pay_vm, name="pay-vm", address="root@10.0.0.3:22")
    runner.run(run.pk)
    run.refresh_from_db()
    assert run.status == "failed" and "允許下發的目錄" in run.error and sim.FILES == {}


@pytest.mark.parametrize(
    "content",
    [
        "{% for a in range(99999) %}{% for b in range(99999) %}{% endfor %}{% endfor %}",
        "{{ 'x' * 800000000 }}",
    ],
)
def test_a_runaway_template_is_stopped_and_the_worker_carries_on(settings, content):
    """rev3 #3: nested loops / huge strings got past the sandbox and hung the worker for hours."""
    settings.CONFIG_RENDER_TIMEOUT = 2
    settings.CONFIG_RENDER_MEMORY_MB = 128
    host = HostContext(name="h", address="1.2.3.4", ip=None)
    started = time.monotonic()
    with pytest.raises(RenderError) as err:
        render_isolated(content, {}, host, template_name="t", version=1)
    assert time.monotonic() - started < 5
    assert "模板錯誤" in str(err.value)
    assert render_isolated("ok {{ a }}\n", {"a": 1}, host, template_name="t", version=1) == "ok 1\n"


def test_file_content_keeps_its_whitespace(world, api):
    """rev3 #4: a cron-like file without its final newline loses its last line."""
    t = ConfigTemplate.objects.create(name="t", code="t", node=world.pay)
    res = api(world.users.ops_pay).post(
        f"/api/v1/config-templates/{t.pk}/versions", {"content": "  a\nb\n\n", "dest": "/etc/xcmdb/a"}, format="json"
    )
    assert res.status_code == 201 and res.json()["content"] == "  a\nb\n\n"


def test_users_template_cannot_remove_the_account_xcmdb_logs_in_with(world, api, cfg, sent, sim):
    """rev3 #5."""
    HostAccess.objects.filter(resource=world.pay_vm).update(user="deploy")
    t = ConfigTemplate.objects.create(name="u", code="u", kind=TemplateKind.USERS)
    v = TemplateVersion.objects.create(
        template=t, number=1, defaults={"users": [{"name": "deploy", "state": "absent"}]}
    )
    run = created(push(api, world.users.ops_pay, v, world.pay_stg, "apply"))
    work(sent)
    h = detail(api, world.users.ops_pay, run["id"])["hosts"][0]
    assert h["status"] == "failed" and "登入這台主機用的帳號" in h["message"]


def test_override_rows_say_which_node_they_belong_to(world, api, cfg):
    """rev3 frontend note: the UI decides the edit button from this, not from 'any config.edit'."""
    TemplateVars.objects.create(template=cfg.nginx, resource=world.pay_srv, values={"a": 1})
    rows = api(world.users.ops_pay).get("/api/v1/config-vars").json()["results"]
    assert rows[0]["scope_node"] == world.pay_prod.pk


# ---------------------------------------------------------------------------------- integrity (rev2)
def test_rejected_and_cancelled_runs_do_not_leave_hosts_waiting(world, api, cfg, sent):
    """rev2 #4."""
    rejected = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    api(world.users.admin).post(f"/api/v1/approvals/{rejected['approval']}/reject", {"comment": "no"})
    cancelled = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg, "apply"))
    api(world.users.ops_pay).post(f"/api/v1/config-runs/{cancelled['id']}/cancel")
    for rid in (rejected["id"], cancelled["id"]):
        body = detail(api, world.users.ops_pay, rid)
        assert {h["status"] for h in body["hosts"]} == {"skipped"}
        assert body["stats"]["skipped"] == len(body["hosts"])


@pytest.mark.django_db(transaction=True)
def test_one_db_error_does_not_stop_the_heartbeat(monkeypatch, settings):
    """rev2 #3: the reaper used to fail a live push after one failed heartbeat UPDATE."""
    settings.COLLECT_STALE_SECONDS = 4  # beats every 1 s
    calls = {"n": 0}
    real = runner._mine

    def flaky(run):
        qs = real(run)
        if threading.current_thread().name.startswith("heartbeat-") and calls["n"] == 0:
            calls["n"] += 1

            class Boom:
                def update(self, **kw):
                    raise RuntimeError("database hiccup")

            return Boom()
        return qs

    monkeypatch.setattr(runner, "_mine", flaky)

    class Row:
        pk, attempts = 0, 1

    beat = runner._Heartbeat(Row())
    beat.start()
    time.sleep(2.5)
    alive = beat.is_alive()
    beat.stop()
    connection.close()
    assert calls["n"] == 1 and alive, "the heartbeat thread must survive one failed beat"


def test_seed_reset_with_runs_still_works(world, api, cfg, sent):
    created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    call_command("seed_demo", "--reset")
    assert ConfigRun.objects.count() == 0 and HostAccess.objects.count() == 5
