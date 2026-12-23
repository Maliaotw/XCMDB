from pathlib import Path

import pytest
from django.core.management import call_command

from apps.inventory.models import Resource

pytestmark = pytest.mark.django_db

BACKEND = Path(__file__).resolve().parent.parent


def test_seed_demo_builds_the_qingshi_company_and_is_idempotent(capsys):
    call_command("seed_demo")
    total = Resource.objects.count()
    assert total == 598  # incl. the VM built by the seeded 完成 VM 申請 and the 5 config-push fake hosts
    unassigned = Resource.objects.filter(node=None).count()
    assert 0.05 < unassigned / total < 0.12
    from apps.configmgmt.models import ConfigTemplate, HostAccess, TemplateVersion

    assert HostAccess.objects.count() == 5 and ConfigTemplate.objects.count() == 3
    assert TemplateVersion.objects.filter(template__code="nginx-site").count() == 2
    call_command("seed_demo")
    assert Resource.objects.count() == total
    assert "略過" in capsys.readouterr().out
    call_command("seed_demo", "--reset")  # a reset wipes runs/templates first instead of hitting PROTECT
    assert Resource.objects.count() == total and HostAccess.objects.count() == 5


def test_seeded_ops_sees_only_pay(api, django_user_model):
    call_command("seed_demo")
    ops = django_user_model.objects.get(username="ops")
    data = api(ops).get("/api/v1/resources?page_size=200").json()
    assert data["count"] > 0
    assert all(r["node_label"].startswith("支付") for r in data["results"])


def test_not_found_is_a_problem_document(world, api):
    res = api(world.users.admin).get("/api/v1/resources/999999")
    assert res.status_code == 404
    body = res.json()
    assert set(body) >= {"type", "title", "status", "detail"}


def test_committed_openapi_schema_is_up_to_date(tmp_path):
    out = tmp_path / "openapi.yaml"
    call_command("spectacular", "--file", str(out), "--validate", "--fail-on-warn")
    committed = BACKEND / "openapi.yaml"
    assert committed.exists(), "run `just schema` to create backend/openapi.yaml"
    assert out.read_text() == committed.read_text(), "openapi.yaml is stale: run `just schema` and commit it"


def test_swagger_ui_is_served(client):
    assert client.get("/api/docs").status_code == 200
