import pytest
from django.core.exceptions import ValidationError

from apps.org.models import BusinessNode, NodeKind

pytestmark = pytest.mark.django_db


def test_paths_are_materialized(world):
    assert world.root.path == f"/{world.root.pk}/"
    assert world.pay_prod.path == f"/{world.root.pk}/{world.pay.pk}/{world.pay_api.pk}/{world.pay_prod.pk}/"
    assert world.pay_prod.depth == 3


def test_subtree_query(world):
    ids = set(BusinessNode.objects.subtree_of([world.pay.path]).values_list("pk", flat=True))
    assert ids == {world.pay.pk, world.pay_api.pk, world.pay_prod.pk, world.pay_stg.pk}


def test_moving_a_node_moves_its_descendants(world):
    world.pay_api.parent = world.member
    world.pay_api.save()
    world.pay_prod.refresh_from_db()
    assert world.pay_prod.path.startswith(world.member.path)
    assert world.pay_prod.depth == 3


def test_kind_must_follow_the_tree_levels(world):
    bad = BusinessNode(name="x", code="x", kind=NodeKind.ENV, parent=world.root)
    with pytest.raises(ValidationError):
        bad.clean()


def test_tree_for_ops_shows_only_its_line_with_context_root(world, api):
    data = api(world.users.ops_pay).get("/api/v1/business-nodes/tree").json()
    assert data["unassigned_count"] is None
    [root] = data["nodes"]
    assert root["id"] == world.root.pk and root["accessible"] is False
    assert [c["name"] for c in root["children"]] == ["Pay"]
    pay = root["children"][0]
    assert pay["accessible"] is True
    assert pay["resource_count"] == 4  # srv, ec2, db (prod) + vm (staging)


def test_tree_for_admin_counts_everything_and_unassigned(world, api):
    data = api(world.users.admin).get("/api/v1/business-nodes/tree").json()
    [root] = data["nodes"]
    assert root["accessible"] is True
    assert {c["name"] for c in root["children"]} == {"Pay", "Member"}
    assert data["unassigned_count"] == 1


def test_ops_cannot_create_business_nodes(world, api):
    res = api(world.users.ops_pay).post(
        "/api/v1/business-nodes", {"name": "New", "code": "new", "kind": "service", "parent": world.pay.pk}
    )
    assert res.status_code == 403


def test_admin_creates_service_under_line_but_not_env_under_company(world, api):
    client = api(world.users.admin)
    ok = client.post(
        "/api/v1/business-nodes", {"name": "Risk", "code": "risk", "kind": "service", "parent": world.pay.pk}
    )
    assert ok.status_code == 201, ok.json()
    bad = client.post("/api/v1/business-nodes", {"name": "e", "code": "e", "kind": "env", "parent": world.root.pk})
    assert bad.status_code == 400
    assert bad.json()["errors"]["kind"]


def test_deleting_a_node_in_use_is_409(world, api):
    res = api(world.users.admin).delete(f"/api/v1/business-nodes/{world.pay_prod.pk}")
    assert res.status_code == 409


def test_cannot_change_kind_of_a_node_with_children(world, api):
    res = api(world.users.admin).patch(f"/api/v1/business-nodes/{world.pay.pk}", {"kind": "service"})
    assert res.status_code == 400
