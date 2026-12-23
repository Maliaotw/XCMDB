import pytest

pytestmark = pytest.mark.django_db


def test_ops_can_reassign_within_its_line(world, api):
    res = api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"node": world.pay_stg.pk})
    assert res.status_code == 200, res.json()
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.node == world.pay_stg


def test_ops_cannot_move_a_resource_out_of_its_line(world, api):
    """An out-of-scope node looks exactly like a node that doesn't exist (no name, no existence oracle)."""
    client = api(world.users.ops_pay)
    hidden = client.patch(f"/api/v1/resources/{world.pay_srv.pk}", {"node": world.member_prod.pk})
    missing = client.patch(f"/api/v1/resources/{world.pay_srv.pk}", {"node": 999999})
    assert hidden.status_code == missing.status_code == 400
    assert "Member" not in str(hidden.json())
    assert hidden.json()["errors"]["node"][0].replace(str(world.member_prod.pk), "X") == missing.json()["errors"][
        "node"
    ][0].replace("999999", "X")


def test_visible_node_without_change_permission_is_403(world, api):
    from .conftest import bind

    bind(world.users.ops_pay, "viewer", world.root)  # can now see Member, still only change Pay
    res = api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"node": world.member_prod.pk})
    assert res.status_code == 403


def test_ops_cannot_unassign_a_resource(world, api):
    res = api(world.users.ops_pay).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"node": None})
    assert res.status_code == 403


def test_viewer_cannot_write(world, api):
    res = api(world.users.viewer).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": "x"})
    assert res.status_code == 403


def test_resource_identity_fields_are_read_only(world, api):
    api(world.users.admin).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"name": "renamed", "kind": "vm"})
    world.pay_srv.refresh_from_db()
    assert world.pay_srv.name == "pay-srv" and world.pay_srv.kind == "server"


def test_ops_can_rack_a_device_in_its_line(world, api):
    res = api(world.users.ops_pay).post(
        "/api/v1/devices",
        {
            "name": "pay-new",
            "sn": "SN-NEW",
            "device_kind": "server",
            "rack": world.rack.pk,
            "u_start": 30,
            "u_height": 2,
            "node": world.pay_prod.pk,
        },
    )
    assert res.status_code == 201, res.json()
    assert res.json()["u_end"] == 31


def test_ops_cannot_create_unassigned_device(world, api):
    res = api(world.users.ops_pay).post("/api/v1/devices", {"name": "x", "sn": "SN-X", "device_kind": "server"})
    assert res.status_code == 403


def test_ops_cannot_delete_without_delete_permission(world, api):
    assert api(world.users.ops_pay).delete(f"/api/v1/devices/{world.pay_srv.pk}").status_code == 403
    assert api(world.users.admin).delete(f"/api/v1/devices/{world.pay_srv.pk}").status_code == 204


def test_idc_is_readable_by_ops_but_only_root_admin_changes_it(world, api):
    ops = api(world.users.ops_pay)
    assert ops.get("/api/v1/idcs").status_code == 200
    assert ops.get(f"/api/v1/idcs/{world.idc.pk}").status_code == 200
    assert ops.post("/api/v1/idcs", {"name": "IDC-2", "code": "idc2"}).status_code == 403
    assert ops.patch(f"/api/v1/racks/{world.rack.pk}", {"remark": "x"}).status_code == 403
    assert api(world.users.admin).post("/api/v1/idcs", {"name": "IDC-2", "code": "idc2"}).status_code == 201


def test_rack_cannot_shrink_below_its_devices(world, api):
    res = api(world.users.admin).patch(f"/api/v1/racks/{world.rack.pk}", {"height": 10})
    assert res.status_code == 400
