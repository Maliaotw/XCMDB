"""Every list/detail endpoint must only return rows inside the caller's 業務線 scope."""

import pytest

pytestmark = pytest.mark.django_db

SCOPED_ENDPOINTS = ["resources", "devices", "vms", "cloud-instances", "cloud-databases"]

PLATFORM_ENDPOINTS = ["idcs", "racks", "vcenters", "clusters", "hypervisors", "cloud-accounts"]

ALL_GET_URLS = [f"/api/v1/{e}" for e in SCOPED_ENDPOINTS + PLATFORM_ENDPOINTS] + [
    "/api/v1/business-nodes",
    "/api/v1/business-nodes/tree",
    "/api/v1/me",
    "/api/v1/me/permissions",
    "/api/v1/users",
    "/api/v1/dashboard/summary",
    "/api/v1/roles",
    "/api/v1/permissions",
    "/api/v1/role-bindings",
    "/api/v1/collect-sources",
    "/api/v1/jobs",
    "/api/v1/changes",
    "/api/v1/audit-logs",
    "/api/v1/timeline",
    "/api/v1/approvals",
    "/api/v1/vm-requests",
    "/api/v1/config-templates",
    "/api/v1/config-vars",
    "/api/v1/config-hosts",
    "/api/v1/config-runs",
    "/api/v1/me/tokens",
    "/api/v1/users/1/permissions",
]


def names(res):
    body = res.json()
    rows = body["results"] if isinstance(body, dict) and "results" in body else body
    return {r["name"] for r in rows}


@pytest.mark.parametrize("url", ALL_GET_URLS)
def test_every_endpoint_requires_login(world, api, url):
    res = api().get(url)
    assert res.status_code == 401
    assert res["Content-Type"].startswith("application/problem+json")


@pytest.mark.parametrize("endpoint", SCOPED_ENDPOINTS)
def test_ops_only_sees_its_business_line(world, api, endpoint):
    res = api(world.users.ops_pay).get(f"/api/v1/{endpoint}?page_size=100")
    assert res.status_code == 200
    got = names(res)
    assert got, "ops should see something in its own line"
    assert all(n.startswith("pay-") for n in got), got


@pytest.mark.parametrize("endpoint", SCOPED_ENDPOINTS)
def test_root_viewer_sees_every_line(world, api, endpoint):
    got = names(api(world.users.viewer).get(f"/api/v1/{endpoint}?page_size=100"))
    assert any(n.startswith("pay-") for n in got) and any(n.startswith("member-") for n in got)


@pytest.mark.parametrize("endpoint", SCOPED_ENDPOINTS + PLATFORM_ENDPOINTS)
def test_user_without_bindings_is_forbidden(world, api, endpoint):
    assert api(world.users.nobody).get(f"/api/v1/{endpoint}").status_code == 403


@pytest.mark.parametrize(
    ("endpoint", "attr"),
    [
        ("resources", "member_srv"),
        ("devices", "member_srv"),
        ("vms", "member_vm"),
        ("cloud-instances", "member_ec2"),
        ("cloud-databases", "member_db"),
    ],
)
def test_detail_outside_scope_is_404(world, api, endpoint, attr):
    obj = getattr(world, attr)
    assert api(world.users.ops_pay).get(f"/api/v1/{endpoint}/{obj.pk}").status_code == 404
    assert api(world.users.viewer).get(f"/api/v1/{endpoint}/{obj.pk}").status_code == 200


def test_unassigned_only_visible_with_root_binding(world, api):
    assert "orphan-srv" in names(api(world.users.viewer).get("/api/v1/resources?unassigned=true"))
    assert "orphan-srv" not in names(api(world.users.ops_pay).get("/api/v1/resources?page_size=100"))


def test_binding_on_an_env_covers_only_that_env(world, api):
    got = names(api(world.users.ops_member_stg).get("/api/v1/resources?page_size=100"))
    assert got == {"esxi-1"}


def test_node_filter_returns_whole_subtree(world, api):
    got = names(api(world.users.admin).get(f"/api/v1/resources?node={world.pay.pk}&page_size=100"))
    assert got == {"pay-srv", "pay-vm", "pay-ec2", "pay-db"}


def test_resource_list_has_bounded_queries(world, api, django_assert_max_num_queries):
    client = api(world.users.ops_pay)
    with django_assert_max_num_queries(8):
        assert client.get("/api/v1/resources?page_size=100").status_code == 200


def test_dashboard_is_scoped(world, api):
    ops = api(world.users.ops_pay).get("/api/v1/dashboard/summary").json()
    admin = api(world.users.admin).get("/api/v1/dashboard/summary").json()
    assert ops["total"] == 4 and ops["unassigned"] is None
    assert [line["name"] for line in ops["by_line"]] == ["Pay"]
    assert admin["total"] == 10 and admin["unassigned"] == 1


def test_resource_detail_shows_chain_from_rack_to_vm(world, api):
    data = api(world.users.admin).get(f"/api/v1/resources/{world.pay_vm.pk}").json()
    assert [h["type"] for h in data["chain"]] == ["idc", "rack", "device", "vcenter", "cluster", "hypervisor", "vm"]
    # ops_pay can open the VM but not the member-owned ESXi server it runs on
    hops = api(world.users.ops_pay).get(f"/api/v1/resources/{world.pay_vm.pk}").json()["chain"]
    device_hop = next(h for h in hops if h["type"] == "device")
    assert device_hop["resource_id"] is None
