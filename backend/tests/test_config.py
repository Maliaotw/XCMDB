"""配置管理（第四期）：模板 → dry-run → 審批 → 下發 → 逐台結果、重跑、回滾，全部走 API."""

import pytest
from django.test import override_settings

from apps.approvals.models import ApprovalRequest
from apps.audit.models import AuditLog
from apps.configmgmt import runner
from apps.configmgmt.executors import SimExecutor
from apps.configmgmt.models import (
    ConfigRun,
    ConfigTemplate,
    HostAccess,
    TemplateKind,
    TemplateVars,
    TemplateVersion,
    Validator,
)

pytestmark = pytest.mark.django_db

NGINX = "server {\n    listen {{ listen_port }};\n    server_name {{ server_name | default(host.name) }};\n    client_max_body_size {{ size }};\n}\n"


@pytest.fixture(autouse=True)
def sim(settings):
    settings.CONFIG_EXECUTOR = "sim"
    SimExecutor.reset()
    yield SimExecutor
    SimExecutor.reset()


@pytest.fixture
def sent(monkeypatch):
    """Runs the code queued; a test drives the worker with `work()`."""
    out = []
    monkeypatch.setattr(runner, "enqueue", lambda run, countdown=0: out.append(run.pk))
    return out


def work(sent):
    while sent:
        runner.run(sent.pop(0))


@pytest.fixture
def cfg(world):
    """Four 可下發主機: two in pay/prod, one in pay/staging, one in member/prod. One platform template, one pay template."""
    for res, addr in [
        (world.pay_srv, "10.0.0.1"),
        (world.pay_ec2, "10.0.0.2"),
        (world.pay_vm, "10.0.0.3"),
        (world.member_vm, "10.0.1.1"),
    ]:
        HostAccess.objects.create(resource=res, address=addr)
    nginx = ConfigTemplate.objects.create(name="nginx", code="nginx", kind=TemplateKind.FILE)
    v1 = TemplateVersion.objects.create(
        template=nginx, number=1, content=NGINX, dest="/etc/nginx/app.conf", defaults={"listen_port": 80, "size": "10m"}
    )
    v2 = TemplateVersion.objects.create(
        template=nginx,
        number=2,
        content=NGINX,
        dest="/etc/nginx/app.conf",
        defaults={"listen_port": 8080, "size": "10m"},
    )
    pay_only = ConfigTemplate.objects.create(name="pay-only", code="pay-only", node=world.pay)
    pv1 = TemplateVersion.objects.create(
        template=pay_only, number=1, content="x={{ x }}\n", dest="/etc/xcmdb/x", defaults={"x": 1}
    )
    return type("Cfg", (), {"nginx": nginx, "v1": v1, "v2": v2, "pay_only": pay_only, "pv1": pv1})


def push(api, user, version, node, mode="check", **kw):
    return api(user).post(
        "/api/v1/config-runs", {"version": version.pk, "node": node.pk, "mode": mode, **kw}, format="json"
    )


def created(res):
    assert res.status_code == 201, res.json()
    return res.json()


def detail(api, user, run_id):
    res = api(user).get(f"/api/v1/config-runs/{run_id}")
    assert res.status_code == 200, res.json()
    return res.json()


def hosts(body):
    return {h["name"]: h for h in body["hosts"]}


# ---------------------------------------------------------------------------------- acceptance 1
def test_dry_run_shows_diff_and_changes_nothing_then_second_push_reports_no_change(world, api, cfg, sent, sim):
    ops = world.users.ops_pay
    run = created(push(api, ops, cfg.v1, world.pay_stg, "check"))
    assert run["status"] == "queued" and not run["needs_approval"]
    work(sent)
    body = detail(api, ops, run["id"])
    assert body["status"] == "succeeded"
    h = hosts(body)["pay-vm"]
    assert h["status"] == "changed"
    assert "+    listen 80;" in h["diff"] and "+    server_name pay-vm;" in h["diff"]
    assert sim.FILES == {}, "a dry-run must not write anything"

    first = created(push(api, ops, cfg.v1, world.pay_stg, "apply"))
    work(sent)
    assert hosts(detail(api, ops, first["id"]))["pay-vm"]["status"] == "changed"
    assert sim.FILES[("10.0.0.3", "/etc/nginx/app.conf")].startswith("server {\n    listen 80;")

    second = created(push(api, ops, cfg.v1, world.pay_stg, "apply"))
    work(sent)
    body = detail(api, ops, second["id"])
    assert body["status"] == "succeeded"
    assert {h["status"] for h in body["hosts"]} == {"ok"}, "the same template twice: nothing to change"
    assert body["stats"]["ok"] == 1 and body["stats"]["changed"] == 0


# ---------------------------------------------------------------------------------- 審批
def test_real_push_to_prod_waits_for_approval_and_requester_cannot_approve(world, api, cfg, sent, sim):
    ops, admin = world.users.ops_pay, world.users.admin
    preview = api(ops).post(
        "/api/v1/config-runs/preview", {"version": cfg.v1.pk, "node": world.pay.pk, "mode": "apply"}, format="json"
    )
    assert preview.json() == {"host_count": 3, "hosts": ["pay-ec2", "pay-srv", "pay-vm"], "needs_approval": True}

    run = created(push(api, ops, cfg.v1, world.pay, "apply"))
    assert run["status"] == "awaiting_approval" and run["needs_approval"] and run["approval"]
    assert sent == [], "nothing runs before 審批"
    approval = ApprovalRequest.objects.get(pk=run["approval"])
    assert approval.kind == "config.push" and approval.node == world.pay

    listed = api(admin).get("/api/v1/approvals?status=pending").json()["results"]
    row = next(a for a in listed if a["id"] == approval.pk)
    assert row["kind"] == "config.push" and row["subject_id"] == run["id"] and row["can_decide"]

    assert api(ops).post(f"/api/v1/approvals/{approval.pk}/approve", {}).status_code == 403
    assert api(admin).post(f"/api/v1/approvals/{approval.pk}/approve", {"comment": "ok"}).status_code == 200
    assert api(admin).post(f"/api/v1/approvals/{approval.pk}/approve", {}).status_code == 409
    work(sent)
    body = detail(api, ops, run["id"])
    assert body["status"] == "succeeded" and body["decided_by_name"] == "admin"
    assert len(sim.FILES) == 3


def test_dry_run_on_prod_needs_no_approval(world, api, cfg, sent):
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "check"))
    assert run["status"] == "queued" and not run["needs_approval"] and run["approval"] is None


def test_rejected_push_never_runs(world, api, cfg, sent, sim):
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    assert (
        api(world.users.admin).post(f"/api/v1/approvals/{run['approval']}/reject", {"comment": "先別動"}).status_code
        == 200
    )
    work(sent)
    body = detail(api, world.users.ops_pay, run["id"])
    assert body["status"] == "rejected" and "先別動" in body["log"] and sim.FILES == {}


def test_promote_dry_run_to_real_push_same_hosts(world, api, cfg, sent, sim):
    ops = world.users.ops_pay
    dry = created(push(api, ops, cfg.v1, world.pay_stg, "check"))
    work(sent)
    real = created(api(ops).post(f"/api/v1/config-runs/{dry['id']}/promote"))
    assert real["mode"] == "apply" and real["parent"] == dry["id"]
    work(sent)
    assert detail(api, ops, real["id"])["status"] == "succeeded" and len(sim.FILES) == 1


# ---------------------------------------------------------------------------------- acceptance 3
def test_one_host_down_fails_alone_and_only_it_is_rerun(world, api, cfg, sent, sim):
    ops, admin = world.users.ops_pay, world.users.admin
    sim.DOWN.add("10.0.0.2")  # pay-ec2
    run = created(push(api, ops, cfg.v1, world.pay_prod, "apply"))
    api(admin).post(f"/api/v1/approvals/{run['approval']}/approve", {})
    work(sent)
    body = detail(api, ops, run["id"])
    assert body["status"] == "partial"
    h = hosts(body)
    assert h["pay-ec2"]["status"] == "unreachable" and "10.0.0.2" in h["pay-ec2"]["message"]
    assert h["pay-srv"]["status"] == "changed"

    sim.DOWN.clear()
    again = created(api(ops).post(f"/api/v1/config-runs/{run['id']}/rerun", {"only_failed": True}, format="json"))
    assert [h["name"] for h in again["hosts"]] == ["pay-ec2"] and again["parent"] == run["id"]
    api(admin).post(f"/api/v1/approvals/{again['approval']}/approve", {})
    work(sent)
    body = detail(api, ops, again["id"])
    assert body["status"] == "succeeded" and hosts(body)["pay-ec2"]["status"] == "changed"

    nothing = api(ops).post(f"/api/v1/config-runs/{again['id']}/rerun", {"only_failed": True}, format="json")
    assert nothing.status_code == 400


def test_rerun_with_an_old_version_is_the_rollback(world, api, cfg, sent, sim):
    ops = world.users.ops_pay
    created(push(api, ops, cfg.v1, world.pay_stg, "apply"))
    work(sent)
    v2 = created(push(api, ops, cfg.v2, world.pay_stg, "apply"))
    work(sent)
    assert "listen 8080;" in sim.FILES[("10.0.0.3", "/etc/nginx/app.conf")]
    back = created(
        api(ops).post(
            f"/api/v1/config-runs/{v2['id']}/rerun", {"only_failed": False, "version": cfg.v1.pk}, format="json"
        )
    )
    assert back["version_number"] == 1
    work(sent)
    body = detail(api, ops, back["id"])
    assert "-    listen 8080;" in body["hosts"][0]["diff"] and "+    listen 80;" in body["hosts"][0]["diff"]
    assert "listen 80;" in sim.FILES[("10.0.0.3", "/etc/nginx/app.conf")]

    other = ConfigTemplate.objects.create(name="o", code="o")
    ov = TemplateVersion.objects.create(template=other, number=1, content="x", dest="/x")
    res = api(ops).post(f"/api/v1/config-runs/{v2['id']}/rerun", {"version": ov.pk}, format="json")
    assert res.status_code == 400


# ---------------------------------------------------------------------------------- acceptance 2: scope
def test_viewer_sees_runs_but_cannot_push(world, api, cfg, sent):
    created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg))
    viewer = world.users.viewer
    assert api(viewer).get("/api/v1/config-runs").json()["count"] == 1
    tpl = api(viewer).get(f"/api/v1/config-templates/{cfg.nginx.pk}").json()
    assert tpl["can_push"] is False and tpl["can_edit"] is False
    assert push(api, viewer, cfg.v1, world.pay_stg).status_code == 403
    run_id = ConfigRun.objects.get().pk
    assert api(viewer).post(f"/api/v1/config-runs/{run_id}/rerun", {}, format="json").status_code == 403
    assert api(viewer).post(f"/api/v1/config-runs/{run_id}/cancel").status_code == 403


def test_other_line_cannot_see_or_push_to_pay(world, api, cfg, sent):
    pay_run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg))
    member = world.users.ops_member_stg
    assert api(member).get("/api/v1/config-runs").json()["count"] == 0
    assert api(member).get(f"/api/v1/config-runs/{pay_run['id']}").status_code == 404
    assert api(member).post(f"/api/v1/config-runs/{pay_run['id']}/rerun", {}, format="json").status_code == 404
    res = push(api, member, cfg.v1, world.pay_stg)
    assert res.status_code == 400 and "node" in res.json()["errors"]  # same answer as a node that doesn't exist
    hosts_seen = {h["resource_name"] for h in api(member).get("/api/v1/config-hosts").json()["results"]}
    assert hosts_seen == set(), "member/staging has no 可下發主機; pay's are invisible"
    assert api(world.users.nobody).get("/api/v1/config-runs").status_code == 403


def test_line_template_is_invisible_to_other_lines_and_stays_inside_its_line(world, api, cfg, sent):
    member = world.users.ops_member_stg
    names = {t["code"] for t in api(member).get("/api/v1/config-templates").json()["results"]}
    assert names == {"nginx"}, "platform templates for everyone with config.view; pay's own one only for pay"
    assert api(member).get(f"/api/v1/config-templates/{cfg.pay_only.pk}").status_code == 404
    # even the platform admin can't push pay's template onto member hosts
    res = push(api, world.users.admin, cfg.pv1, world.member_prod)
    assert res.status_code == 400 and "只能下發到它底下" in str(res.json())


def test_only_root_edits_platform_templates_lines_edit_their_own(world, api, cfg):
    ops = world.users.ops_pay
    body = {"content": "a={{ a }}\n", "dest": "/etc/xcmdb/a", "defaults": {"a": 1}, "note": "改"}
    assert api(ops).post(f"/api/v1/config-templates/{cfg.nginx.pk}/versions", body, format="json").status_code == 403
    assert api(ops).patch(f"/api/v1/config-templates/{cfg.nginx.pk}", {"name": "x"}, format="json").status_code == 403
    res = api(ops).post(f"/api/v1/config-templates/{cfg.pay_only.pk}/versions", body, format="json")
    assert res.status_code == 201 and res.json()["number"] == 2
    res = api(ops).post(
        "/api/v1/config-templates", {"name": "t", "code": "t", "kind": "file", "node": world.pay_api.pk}, format="json"
    )
    assert res.status_code == 201
    res = api(ops).post("/api/v1/config-templates", {"name": "t2", "code": "t2", "kind": "file"}, format="json")
    assert res.status_code == 403, "no node = platform template = 公司 only"
    assert AuditLog.objects.filter(target_type="templateversion").count() == 1


# ---------------------------------------------------------------------------------- variables
def test_variables_host_beats_env_beats_line_beats_defaults(world, api, cfg, sent):
    ops = world.users.ops_pay
    for scope, values in [
        ({"node": world.pay.pk}, {"size": "20m", "listen_port": 81}),
        ({"node": world.pay_prod.pk}, {"size": "30m"}),
        ({"resource": world.pay_srv.pk}, {"server_name": "pay.example"}),
    ]:
        res = api(ops).post("/api/v1/config-vars", {"template": cfg.nginx.pk, "values": values, **scope}, format="json")
        assert res.status_code == 201, res.json()["errors"]
    run = created(push(api, ops, cfg.v1, world.pay, "check"))
    work(sent)
    h = hosts(detail(api, ops, run["id"]))
    assert h["pay-srv"]["variables"] == {"listen_port": 81, "size": "30m", "server_name": "pay.example"}
    assert "+    server_name pay.example;" in h["pay-srv"]["diff"]
    assert h["pay-vm"]["variables"] == {"listen_port": 81, "size": "20m"}, "staging: line value, no prod override"


def test_variables_outside_scope_are_refused(world, api, cfg):
    member = world.users.ops_member_stg
    res = api(member).post(
        "/api/v1/config-vars", {"template": cfg.nginx.pk, "node": world.pay.pk, "values": {"size": "1m"}}, format="json"
    )
    assert res.status_code == 400  # node not visible
    res = api(member).post(
        "/api/v1/config-vars",
        {"template": cfg.nginx.pk, "node": world.member.pk, "values": {"size": "1m"}},
        format="json",
    )
    assert res.status_code == 400  # member's own line node, but above its binding (member/staging): not in scope
    res = api(world.users.viewer).post(
        "/api/v1/config-vars", {"template": cfg.nginx.pk, "node": world.pay.pk, "values": {"size": "1m"}}, format="json"
    )
    assert res.status_code == 403  # sees every node (config.view on 公司) but can't edit anywhere
    TemplateVars.objects.create(template=cfg.nginx, node=world.pay, values={"size": "2m"})
    assert api(member).get("/api/v1/config-vars").json()["count"] == 0
    assert api(world.users.viewer).get("/api/v1/config-vars").json()["count"] == 1


# ---------------------------------------------------------------------------------- safety of templates
@pytest.mark.parametrize(
    "content",
    [
        "{{ lookup('pipe', 'id') }}",
        "{{ ''.__class__.__mro__[1].__subclasses__() }}",
        "{{ cycler.__init__.__globals__.os.popen('id').read() }}",
    ],
)
def test_template_cannot_reach_the_worker(world, api, cfg, sent, sim, content):
    t = ConfigTemplate.objects.create(name="evil", code="evil")
    v = TemplateVersion.objects.create(template=t, number=1, content=content, dest="/etc/xcmdb/evil")
    run = created(push(api, world.users.ops_pay, v, world.pay_stg))
    work(sent)
    body = detail(api, world.users.ops_pay, run["id"])
    assert body["status"] == "failed"
    assert body["hosts"][0]["message"].startswith("模板錯誤") and sim.FILES == {}


def test_bad_template_is_refused_at_save_time(world, api, cfg):
    t = ConfigTemplate.objects.create(name="t", code="t", node=world.pay)
    url = f"/api/v1/config-templates/{t.pk}/versions"
    ops = world.users.ops_pay
    assert api(ops).post(url, {"content": "{% for %}", "dest": "/etc/xcmdb/a"}, format="json").status_code == 400
    assert api(ops).post(url, {"content": "a", "dest": "/etc/../shadow"}, format="json").status_code == 400
    assert api(ops).post(url, {"content": "a", "dest": "relative/path"}, format="json").status_code == 400
    assert api(ops).post(url, {"content": "a", "dest": "/etc/xcmdb/a", "mode": "777"}, format="json").status_code == 400


@pytest.mark.parametrize(
    ("users", "why"),
    [
        ([{"name": "root"}], "系統帳號"),
        ([{"name": "x", "shell": "/bin/zsh -c id"}], "shell"),
        ([{"name": "{{ lookup('pipe','id') }}"}], "name"),
        ([{"name": "a", "groups": "wheel"}], "不認得"),
        ("deploy", "清單"),
    ],
)
def test_users_template_only_takes_plain_accounts(world, api, users, why):
    t = ConfigTemplate.objects.create(name="u", code="u", kind=TemplateKind.USERS, node=world.pay)
    res = api(world.users.ops_pay).post(
        f"/api/v1/config-templates/{t.pk}/versions", {"defaults": {"users": users}}, format="json"
    )
    assert res.status_code == 400 and why in str(res.json()), res.json()


def test_users_template_is_idempotent(world, api, cfg, sent, sim):
    t = ConfigTemplate.objects.create(name="u", code="u", kind=TemplateKind.USERS)
    v = TemplateVersion.objects.create(template=t, number=1, defaults={"users": [{"name": "deploy"}]})
    ops = world.users.ops_pay
    first = created(push(api, ops, v, world.pay_stg, "apply"))
    work(sent)
    assert detail(api, ops, first["id"])["hosts"][0]["status"] == "changed"
    second = created(push(api, ops, v, world.pay_stg, "apply"))
    work(sent)
    assert detail(api, ops, second["id"])["hosts"][0]["status"] == "ok"


# ---------------------------------------------------------------------------------- worker side
def test_a_second_worker_cannot_run_the_same_run_twice(world, api, cfg, sent, sim):
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg, "apply"))
    runner.run(run["id"])
    runner.run(run["id"])
    row = ConfigRun.objects.get(pk=run["id"])
    assert row.attempts == 1 and row.status == "succeeded"


def test_dead_worker_fails_the_run_and_failed_hosts_can_be_rerun(world, api, cfg, sent):
    from datetime import timedelta

    from django.utils import timezone

    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg, "apply"))
    ConfigRun.objects.filter(pk=run["id"]).update(
        status="running", running=True, attempts=1, heartbeat_at=timezone.now() - timedelta(hours=1)
    )
    assert runner.reap_stale(60) == 1
    body = detail(api, world.users.ops_pay, run["id"])
    assert body["status"] == "failed" and "worker 中斷" in body["error"]
    assert body["hosts"][0]["status"] == "failed"
    assert created(api(world.users.ops_pay).post(f"/api/v1/config-runs/{run['id']}/rerun", {}, format="json"))


def test_cancel_waiting_push_withdraws_its_approval(world, api, cfg, sent):
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    res = api(world.users.ops_pay).post(f"/api/v1/config-runs/{run['id']}/cancel")
    assert res.status_code == 200 and res.json()["status"] == "cancelled"
    assert ApprovalRequest.objects.get(pk=run["approval"]).status == "withdrawn"
    assert api(world.users.admin).post(f"/api/v1/approvals/{run['approval']}/approve", {}).status_code == 409


def test_executor_unavailable_fails_every_host_with_the_reason(world, api, cfg, sent, settings, tmp_path):
    settings.CONFIG_EXECUTOR = "ansible"
    settings.CONFIG_SSH_KEY_FILE = str(tmp_path / "missing")
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg, "apply"))
    work(sent)
    body = detail(api, world.users.ops_pay, run["id"])
    assert body["status"] == "failed" and "SSH 金鑰" in body["hosts"][0]["message"]


def test_audit_trail_of_a_push(world, api, cfg, sent):
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_prod, "apply"))
    api(world.users.admin).post(f"/api/v1/approvals/{run['approval']}/approve", {})
    work(sent)
    actions = list(AuditLog.objects.order_by("id").values_list("action", "actor_name"))
    assert (
        ("config_run", "ops_pay") in actions and ("approve", "admin") in actions and ("config_done", "系統") in actions
    )
    timeline = api(world.users.ops_member_stg).get("/api/v1/audit-logs")
    assert timeline.status_code in (200, 403)
    if timeline.status_code == 200:
        assert all(r["target_type"] != "configrun" for r in timeline.json()["results"])


def test_host_access_scope(world, api, cfg):
    member = world.users.ops_member_stg
    res = api(member).post("/api/v1/config-hosts", {"resource": world.pay_db.pk}, format="json")
    assert res.status_code == 400  # pay resource invisible to member
    res = api(world.users.ops_pay).post("/api/v1/config-hosts", {"resource": world.pay_db.pk}, format="json")
    assert res.status_code == 400 and "只有伺服器" in str(res.json())
    access = HostAccess.objects.get(resource=world.pay_vm)
    assert api(member).patch(f"/api/v1/config-hosts/{access.pk}", {"port": 2222}, format="json").status_code == 404
    assert (
        api(world.users.viewer).patch(f"/api/v1/config-hosts/{access.pk}", {"port": 2222}, format="json").status_code
        == 403
    )
    res = api(world.users.ops_pay).patch(f"/api/v1/config-hosts/{access.pk}", {"port": 70000}, format="json")
    assert res.status_code == 400


@override_settings(CONFIG_APPROVAL_ENV_CODES=["prod", "staging"])
def test_which_environments_need_approval_is_a_setting(world, api, cfg, sent):
    run = created(push(api, world.users.ops_pay, cfg.v1, world.pay_stg, "apply"))
    assert run["status"] == "awaiting_approval"


def test_sshd_validator_keeps_a_bad_file_off_the_host(world, api, cfg, sent, sim):
    t = ConfigTemplate.objects.create(name="sshd", code="sshd")
    v = TemplateVersion.objects.create(
        template=t,
        number=1,
        content="PermitRootLogin {{ v }}\n",
        dest="/etc/ssh/sshd_config.d/x.conf",
        validate=Validator.SSHD,
        defaults={"v": "maybe"},
    )
    run = created(push(api, world.users.ops_pay, v, world.pay_stg, "apply"))
    work(sent)
    body = detail(api, world.users.ops_pay, run["id"])
    assert body["hosts"][0]["status"] == "failed" and "sshd -t" in body["hosts"][0]["message"] and sim.FILES == {}


def test_ensure_ssh_key_makes_a_private_key_once(tmp_path):
    from django.core.management import call_command

    path = tmp_path / "ssh" / "id_ed25519"
    call_command("ensure_ssh_key", str(path))
    first = path.read_bytes()
    assert first.startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----")
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert (tmp_path / "ssh" / "id_ed25519.pub").read_text().startswith("ssh-ed25519 ")
    call_command("ensure_ssh_key", str(path), "--export-public", str(tmp_path / "pub" / "authorized_keys"))
    assert path.read_bytes() == first, "never replace an existing key (the hosts already trust it)"
    assert (tmp_path / "pub" / "authorized_keys").read_bytes() == (tmp_path / "ssh" / "id_ed25519.pub").read_bytes()
