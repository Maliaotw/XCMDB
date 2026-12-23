"""Agent 回報（第五期）：簽章、擋重放、時間戳、納管狀態、7 天清理、範圍."""

import json
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from apps.agents import services, signing
from apps.agents.models import Agent, AgentNonce, LoadSample
from apps.audit.models import AuditLog
from apps.inventory.models import ManagedState, Resource

pytestmark = pytest.mark.django_db
URL = "/api/v1/agent/report"


def report(**over):
    data = {
        "hostname": "pay-srv",
        "agent_version": "2.0.0",
        "interval": 60,
        "load": {
            "cpu_percent": 12.5,
            "load1": 0.4,
            "load5": 0.3,
            "load15": 0.2,
            "mem_total": 8 * 2**30,
            "mem_used": 2 * 2**30,
            "mem_percent": 25.0,
            "disk_percent": 40.0,
            "net_rx_bps": 1000.0,
            "net_tx_bps": 500.0,
            "process_count": 42,
        },
        "processes": [{"pid": 1, "name": "nginx", "user": "root", "cpu_percent": 1.0, "mem_percent": 0.5, "rss": 1}],
        "listening": [{"proto": "tcp", "address": "0.0.0.0", "port": 80, "pid": 1, "process": "nginx"}],
    }
    data.update(over)
    return data


def register(api, user, resource):
    resp = api(user).post("/api/v1/agents", {"resource": resource.pk}, format="json")
    assert resp.status_code == 201, resp.content
    return resp.json()


def post_signed(client, key_id, secret, data, now=None, headers=None, raw=None):
    body = raw if raw is not None else json.dumps(data).encode()
    hdrs = headers or signing.sign_headers(key_id, secret, "POST", URL, body, now=now)
    meta = {f"HTTP_{k.upper().replace('-', '_')}": v for k, v in hdrs.items()}
    return client.post(URL, data=body, content_type="application/json", **meta), hdrs


@pytest.fixture
def pay_agent(world, api):
    created = register(api, world.users.ops_pay, world.pay_srv)
    return created


def test_backend_and_agent_sign_the_same_way():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
    from xcmdb_agent import signing as agent_signing

    args = ("s3cret", "POST", "/api/v1/agent/report", "1700000000", "n" * 32, b'{"a":1}')
    assert agent_signing.signature(*args) == signing.signature(*args)


def test_signed_report_makes_the_host_managed(world, api, pay_agent):
    resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    assert resp.status_code == 200, resp.content
    assert resp.json()["state"] == "managed"
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.MANAGED
    agent = Agent.objects.get(pk=pay_agent["id"])
    assert agent.snapshot["processes"][0]["name"] == "nginx"
    assert agent.snapshot["listening"][0]["port"] == 80
    assert LoadSample.objects.filter(agent=agent).count() == 1


def test_replayed_request_is_refused(api, pay_agent):
    first, hdrs = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    assert first.status_code == 200
    again, _ = post_signed(api(), None, None, report(), headers=hdrs)
    assert again.status_code == 401
    assert "nonce" in again.json()["detail"]
    assert LoadSample.objects.count() == 1


@pytest.mark.parametrize("offset", [-301, 301, -3600])
def test_timestamp_outside_five_minutes_is_refused(api, pay_agent, offset):
    resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report(), now=time.time() + offset)
    assert resp.status_code == 401
    assert "時間戳" in resp.json()["detail"]
    assert AgentNonce.objects.count() == 0


def test_timestamp_within_window_is_accepted(api, pay_agent):
    resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report(), now=time.time() - 290)
    assert resp.status_code == 200


def test_tampered_body_wrong_secret_unknown_key_are_refused_the_same_way(api, pay_agent):
    body = json.dumps(report()).encode()
    hdrs = signing.sign_headers(pay_agent["key_id"], pay_agent["secret"], "POST", URL, body)
    tampered, _ = post_signed(api(), None, None, None, headers=hdrs, raw=body.replace(b"12.5", b"99.0"))
    wrong, _ = post_signed(api(), pay_agent["key_id"], "not-the-secret", report())
    unknown, _ = post_signed(api(), "agt_0000000000000000", pay_agent["secret"], report())
    for resp in (tampered, wrong, unknown):
        assert resp.status_code == 401
        assert resp.json()["detail"] == "簽章不符"
    # A bad signature must not burn a nonce (or an attacker could block the real agent).
    assert AgentNonce.objects.count() == 0


def test_signature_covers_the_path(api, pay_agent):
    body = json.dumps(report()).encode()
    hdrs = signing.sign_headers(pay_agent["key_id"], pay_agent["secret"], "POST", "/api/v1/other", body)
    resp, _ = post_signed(api(), None, None, None, headers=hdrs, raw=body)
    assert resp.status_code == 401


def test_users_cannot_post_reports(world, api):
    resp = api(world.users.admin).post(URL, report(), format="json")
    assert resp.status_code in (401, 403)
    assert LoadSample.objects.count() == 0


def test_report_is_validated(api, pay_agent):
    too_many = [{"pid": i, "name": "p", "cpu_percent": 0, "mem_percent": 0} for i in range(21)]
    for bad in (report(processes=too_many), report(load={**report()["load"], "cpu_percent": 150})):
        resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], bad)
        assert resp.status_code == 400
    big = {**report(), "pad": "x" * (300 * 1024)}
    resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], big)
    assert resp.status_code == 401
    assert "太大" in resp.json()["detail"]


def test_command_lines_are_not_stored(api, pay_agent):
    procs = [{"pid": 1, "name": "java", "cpu_percent": 1, "mem_percent": 1, "cmdline": "java -Dpassword=hunter2"}]
    resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report(processes=procs))
    assert resp.status_code == 200
    assert "hunter2" not in json.dumps(Agent.objects.get(pk=pay_agent["id"]).snapshot)


def test_silent_agent_becomes_lost_after_five_minutes(world, api, pay_agent):
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    agent = Agent.objects.get(pk=pay_agent["id"])
    now = timezone.now()
    assert services.mark_lost(now + timedelta(minutes=4, seconds=50)) == 0
    assert services.mark_lost(now + timedelta(minutes=5, seconds=10)) == 1
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.LOST
    assert services.state_of(agent, now + timedelta(minutes=6)) == ManagedState.LOST
    # It comes back as soon as it reports again.
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.MANAGED


def test_slow_agent_gets_twice_its_interval(world, api, pay_agent):
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report(interval=300))
    now = timezone.now()
    assert services.mark_lost(now + timedelta(minutes=9)) == 0
    assert services.mark_lost(now + timedelta(minutes=11)) == 1


def test_registered_but_never_reported_is_unmanaged(world, pay_agent):
    services.mark_lost(timezone.now() + timedelta(hours=1))
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.UNMANAGED


def test_samples_older_than_seven_days_are_purged(api, pay_agent):
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    agent = Agent.objects.get(pk=pay_agent["id"])
    base = LoadSample.objects.get()
    now = timezone.now()
    for days in (8, 6):
        LoadSample.objects.create(**{**_sample_fields(base), "at": now - timedelta(days=days)})
    AgentNonce.objects.update(created_at=now - timedelta(hours=1))
    out = services.purge(now)
    assert out == {"samples": 1, "nonces": 1}
    ages = sorted((now - s.at).days for s in LoadSample.objects.filter(agent=agent))
    assert ages == [0, 6]


def _sample_fields(s):
    return {f.name: getattr(s, f.name) for f in LoadSample._meta.fields if f.name not in ("id",)}


# ----------------------------------------------------------------------------- management + scope
def test_secret_is_shown_once_and_never_stored(world, api, pay_agent):
    assert len(pay_agent["secret"]) == 64
    agent = Agent.objects.get(pk=pay_agent["id"])
    assert pay_agent["secret"] not in json.dumps({f.name: str(getattr(agent, f.name)) for f in Agent._meta.fields})
    listed = api(world.users.ops_pay).get("/api/v1/agents").json()
    detail = api(world.users.ops_pay).get(f"/api/v1/agents/{agent.pk}").json()
    assert "secret" not in listed["results"][0]
    assert "secret" not in detail


def test_scope_on_agents(world, api):
    ops = world.users.ops_pay
    member = register(api, world.users.admin, world.member_srv)
    pay = register(api, ops, world.pay_vm)
    listed = {a["resource_name"] for a in api(ops).get("/api/v1/agents").json()["results"]}
    assert listed == {"pay-vm"}
    assert api(ops).get(f"/api/v1/agents/{member['id']}").status_code == 404
    assert api(ops).get(f"/api/v1/agents/{member['id']}/samples").status_code == 404
    assert api(ops).delete(f"/api/v1/agents/{member['id']}").status_code == 404
    # A host outside the scope looks like a host that doesn't exist.
    out = api(ops).post("/api/v1/agents", {"resource": world.member_ec2.pk}, format="json")
    assert out.status_code == 400
    assert api(world.users.viewer).get(f"/api/v1/agents/{pay['id']}").status_code == 200
    assert (
        api(world.users.viewer).post("/api/v1/agents", {"resource": world.pay_ec2.pk}, format="json").status_code == 403
    )
    assert api(world.users.nobody).get("/api/v1/agents").status_code == 403


def test_viewer_on_a_line_cannot_register_on_it(world, api):
    # ops on member/staging only: can see member/prod? no. Can register on member/staging host (esxi-1)? yes.
    resp = api(world.users.ops_member_stg).post("/api/v1/agents", {"resource": world.esxi.pk}, format="json")
    assert resp.status_code == 201


def test_only_hosts_can_have_agents(world, api):
    resp = api(world.users.admin).post("/api/v1/agents", {"resource": world.pay_db.pk}, format="json")
    assert resp.status_code == 400


def test_revoke_then_reregister(world, api, pay_agent):
    client = api()
    post_signed(client, pay_agent["key_id"], pay_agent["secret"], report())
    ops = api(world.users.ops_pay)
    assert ops.post("/api/v1/agents", {"resource": world.pay_srv.pk}, format="json").status_code == 400
    assert ops.delete(f"/api/v1/agents/{pay_agent['id']}").status_code == 204
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.UNMANAGED
    resp, _ = post_signed(client, pay_agent["key_id"], pay_agent["secret"], report())
    assert resp.status_code == 401
    again = register(api, world.users.ops_pay, world.pay_srv)
    assert again["id"] == pay_agent["id"] and again["key_id"] != pay_agent["key_id"]
    resp, _ = post_signed(client, again["key_id"], again["secret"], report())
    assert resp.status_code == 200
    actions = list(AuditLog.objects.filter(target_type="agent").values_list("action", flat=True))
    assert actions.count("agent_register") == 2 and actions.count("agent_revoke") == 1


def test_master_key_change_invalidates_secrets(api, pay_agent, settings):
    settings.AGENT_MASTER_KEY = "rotated"
    resp, _ = post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    assert resp.status_code == 401


def test_samples_endpoint(world, api, pay_agent):
    agent = Agent.objects.get(pk=pay_agent["id"])
    now = timezone.now()
    LoadSample.objects.bulk_create(
        LoadSample(
            agent=agent,
            at=now - timedelta(minutes=i),
            cpu_percent=i % 100,
            load1=0,
            load5=0,
            load15=0,
            mem_percent=50,
            mem_used=1,
            mem_total=2,
        )
        for i in range(0, 60 * 30)
    )
    out = api(world.users.ops_pay).get(f"/api/v1/agents/{agent.pk}/samples?hours=24").json()
    assert out["hours"] == 24 and out["bucket_seconds"] == 240
    assert 300 <= len(out["points"]) <= 361
    times = [p["at"] for p in out["points"]]
    assert times == sorted(times)
    assert api(world.users.ops_pay).get(f"/api/v1/agents/{agent.pk}/samples?hours=x").status_code == 400


def test_resource_list_shows_managed_state(world, api, pay_agent):
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    rows = api(world.users.ops_pay).get("/api/v1/resources?managed_state=managed").json()["results"]
    assert [r["name"] for r in rows] == ["pay-srv"]
    assert Resource.objects.filter(managed_state="managed").count() == 1


def test_dashboard_counts_managed_state_in_scope(world, api, pay_agent):
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    member = register(api, world.users.admin, world.member_srv)
    post_signed(api(), member["key_id"], member["secret"], report())
    mine = {
        c["key"]: c["count"] for c in api(world.users.ops_pay).get("/api/v1/dashboard/summary").json()["by_managed"]
    }
    everyone = {
        c["key"]: c["count"] for c in api(world.users.admin).get("/api/v1/dashboard/summary").json()["by_managed"]
    }
    assert mine["managed"] == 1 and everyone["managed"] == 2


# ----------------------------------------------------------------------------- review fixes (phase 5)
def test_samples_are_at_the_right_instant(world, api, pay_agent):
    """Review: EXTRACT(EPOCH) ran on Taipei wall time, so every point was 8 hours in the future."""
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report())
    out = api(world.users.ops_pay).get(f"/api/v1/agents/{pay_agent['id']}/samples?hours=1").json()
    from datetime import datetime

    last = datetime.fromisoformat(out["points"][-1]["at"])
    assert abs((timezone.now() - last).total_seconds()) <= out["bucket_seconds"]


@pytest.mark.parametrize("ts", ["9" * 5000, "²", "١٢٣", "-1", "1.5"])
def test_odd_timestamps_are_a_401_not_a_500(api, pay_agent, ts):
    body = json.dumps(report()).encode()
    hdrs = signing.sign_headers(pay_agent["key_id"], pay_agent["secret"], "POST", URL, body)
    hdrs[signing.HEADER_TS] = ts
    resp, _ = post_signed(api(), None, None, None, headers=hdrs, raw=body)
    assert resp.status_code == 401


def test_revoke_while_a_report_is_in_flight_wins(world, api, pay_agent):
    agent = Agent.objects.get(pk=pay_agent["id"])  # what the auth class handed the view
    services.revoke(Agent.objects.get(pk=agent.pk))
    with pytest.raises(services.AgentGone):
        services.record_report(agent, report())
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.UNMANAGED


def test_reregister_while_an_old_report_is_in_flight_wins(world, api, pay_agent):
    old = Agent.objects.get(pk=pay_agent["id"])
    api(world.users.ops_pay).delete(f"/api/v1/agents/{old.pk}")
    register(api, world.users.ops_pay, world.pay_srv)
    with pytest.raises(services.AgentGone):
        services.record_report(old, report(hostname="OLD-HOST"))
    fresh = Agent.objects.get(pk=old.pk)
    assert fresh.last_seen_at is None and fresh.hostname == ""


def test_sweeper_puts_hosts_without_an_active_agent_back_to_unmanaged(world):
    Resource.objects.filter(pk=world.pay_srv.pk).update(managed_state=ManagedState.MANAGED)
    services.mark_lost()
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.managed_state == ManagedState.UNMANAGED


def test_huge_numbers_are_a_400(api, pay_agent):
    for load in ({"mem_total": 10**20, "mem_used": 1}, {"process_count": 2**31}):
        resp, _ = post_signed(
            api(), pay_agent["key_id"], pay_agent["secret"], report(load={**report()["load"], **load})
        )
        assert resp.status_code == 400


def test_an_agent_cannot_stay_managed_for_hours_by_claiming_a_long_interval(world, api, pay_agent):
    post_signed(api(), pay_agent["key_id"], pay_agent["secret"], report(interval=3600))
    now = timezone.now()
    assert services.mark_lost(now + timedelta(minutes=14)) == 0
    assert services.mark_lost(now + timedelta(minutes=16)) == 1


def test_resource_filter_is_not_an_existence_oracle(world, api):
    register(api, world.users.admin, world.member_srv)
    ops = api(world.users.ops_pay)
    hidden = ops.get(f"/api/v1/agents?resource={world.member_srv.pk}")
    missing = ops.get("/api/v1/agents?resource=999999")
    assert hidden.status_code == missing.status_code == 200
    assert hidden.json()["count"] == missing.json()["count"] == 0


def test_agent_view_never_reaches_further_than_resource_view(world, api):
    from apps.rbac.models import Permission, Role, RoleBinding

    register(api, world.users.admin, world.member_srv)
    role = Role.objects.create(code="agent-only", name="agent only")
    role.permissions.set(Permission.objects.filter(code="agent.view"))
    RoleBinding.objects.create(user=world.users.nobody, role=role, node=world.root)
    assert api(world.users.nobody).get("/api/v1/agents").json()["count"] == 0
