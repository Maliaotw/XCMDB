import threading

import pytest
from django.db import IntegrityError, OperationalError, connection, transaction

from apps.assets.models import Device, DeviceKind

pytestmark = pytest.mark.django_db


def post_device(client, world, name, u, h=1, rack=None):
    return client.post(
        "/api/v1/devices",
        {
            "name": name,
            "sn": f"SN-{name}",
            "device_kind": "server",
            "rack": (rack or world.rack).pk,
            "u_start": u,
            "u_height": h,
            "node": world.pay_prod.pk,
        },
    )


def test_overlapping_u_is_rejected_with_a_friendly_message(world, api):
    # pay-srv occupies U1–U2
    res = post_device(api(world.users.admin), world, "clash", 2)
    assert res.status_code == 400
    assert res.json()["errors"]["u_start"] == ["U2–U2 和已上架的設備重疊"]


def test_u_clash_message_never_names_a_device_outside_scope(world, api):
    # member-srv at U5 is masked for ops_pay; probing U5 must not reveal its name
    res = post_device(api(world.users.ops_pay), world, "probe", 5)
    assert res.status_code == 400
    assert "member-srv" not in str(res.json())


def test_zero_height_is_a_validation_error_not_a_conflict(world, api):
    res = post_device(api(world.users.admin), world, "flat", 30, h=0)
    assert res.status_code == 400
    assert "u_height" in res.json()["errors"]


def test_adjacent_u_is_fine(world, api):
    assert post_device(api(world.users.admin), world, "next", 3).status_code == 201


def test_device_must_fit_in_the_rack(world, api):
    res = post_device(api(world.users.admin), world, "top", 42, h=2)
    assert res.status_code == 400


def test_database_constraint_blocks_overlap_even_without_validation(world):
    with pytest.raises(IntegrityError), transaction.atomic():
        Device.objects.create(name="raw", sn="SN-RAW", device_kind=DeviceKind.SERVER, rack=world.rack, u_start=2)


@pytest.mark.django_db(transaction=True)
def test_concurrent_placement_only_one_wins(world):
    """Two writers race for U30; validation passes for both, the exclusion constraint picks one."""
    barrier = threading.Barrier(2)
    results: list[str] = []

    def worker(i):
        try:
            barrier.wait()
            with transaction.atomic():
                Device.objects.create(
                    name=f"race-{i}",
                    sn=f"SN-RACE-{i}",
                    device_kind=DeviceKind.SERVER,
                    rack_id=world.rack.pk,
                    u_start=30,
                )
            results.append("ok")
        except IntegrityError:
            results.append("conflict")
        except OperationalError as exc:
            # Two inserts into the GiST index can wait on each other; Postgres then aborts one
            # as a deadlock. Either way the loser is refused, which is what this test is about.
            assert getattr(exc.__cause__, "sqlstate", None) == "40P01", exc
            results.append("conflict")
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["conflict", "ok"]
    assert Device.objects.filter(rack=world.rack, u_start=30).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_racking_via_api_gives_one_201_and_one_friendly_400(world):
    """Same race through the API: the rack lock makes the loser a validation error, never a 500."""
    from rest_framework.test import APIClient

    barrier = threading.Barrier(2)
    codes: list[int] = []

    def worker(i):
        try:
            client = APIClient()
            client.force_authenticate(world.users.admin)
            barrier.wait()
            res = post_device(client, world, f"api-race-{i}", 30)
            codes.append(res.status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [201, 400]


def test_elevation_masks_devices_outside_scope(world, api):
    data = api(world.users.ops_pay).get(f"/api/v1/racks/{world.rack.pk}/elevation").json()
    by_u = {u["u_start"]: u for u in data["units"]}
    assert by_u[1]["name"] == "pay-srv" and not by_u[1]["masked"]
    assert by_u[5]["masked"] and by_u[5]["name"] is None and by_u[5]["device"] is None
    assert data["free_u"] == 42 - (2 + 1 + 1 + 2)


def test_elevation_conflict_via_api_returns_409_when_constraint_fires(world, api, monkeypatch):
    from apps.assets.serializers import DeviceSerializer

    monkeypatch.setattr(DeviceSerializer, "validate", lambda self, attrs: attrs)
    res = post_device(api(world.users.admin), world, "sneaky", 1)
    assert res.status_code == 409
    assert res.json()["detail"] == "這個 U 位已經有設備"
