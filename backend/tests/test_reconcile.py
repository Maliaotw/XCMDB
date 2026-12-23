"""對帳引擎 rules: idempotent, gone/restored, auto-attribution, never overriding people."""

import pytest

from apps.cloud.models import CloudInstance
from apps.collect.collectors.base import CollectError
from apps.collect.models import AttributionRule, ChangeRecord, RuleMatch
from apps.collect.reconcile import Reconciler
from apps.virtualization.models import VirtualMachine

from .collect_helpers import PAY_TAGS, aws_source, cloud_snapshot, vc_snapshot

pytestmark = pytest.mark.django_db


def run(source, snap):
    source.refresh_from_db()
    return Reconciler(source).apply(snap)


def test_first_run_creates_and_second_identical_run_changes_nothing(world):
    src = aws_source()
    snap = cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS), ("i-2", "misc-1", {})], [("db-1", "pay-db", PAY_TAGS)])
    first = run(src, snap)
    assert first["created"] == 3
    count = ChangeRecord.objects.count()
    second = run(src, snap)
    assert second == {"created": 0, "updated": 0, "gone": 0, "restored": 0, "unchanged": 3, "assigned": 0, "skipped": 0}
    assert ChangeRecord.objects.count() == count, "same snapshot twice must not add change records"


def test_field_change_is_recorded_with_old_and_new(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS)]))
    stats = run(
        src, cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS, {"state": "stopped", "instance_type": "m6i.large"})])
    )
    assert stats["updated"] == 1
    rec = ChangeRecord.objects.filter(action="updated").get()
    diff = {c["field"]: (c["old"], c["new"]) for c in rec.changes}
    assert diff == {"state": ("running", "stopped"), "instance_type": ("t3.micro", "m6i.large")}


def test_deleted_instance_becomes_gone_and_comes_back_as_restored(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "a", {}), ("i-2", "b", {})]))
    stats = run(src, cloud_snapshot([("i-1", "a", {})]))
    assert stats["gone"] == 1
    gone = CloudInstance.objects.get(collected_by=src, instance_id="i-2")
    assert gone.gone_at is not None
    assert ChangeRecord.objects.filter(resource=gone, action="gone").exists()
    # running again with the same (smaller) snapshot doesn't mark it gone twice
    assert run(src, cloud_snapshot([("i-1", "a", {})]))["gone"] == 0
    stats = run(src, cloud_snapshot([("i-1", "a", {}), ("i-2", "b", {})]))
    assert stats["restored"] == 1
    gone.refresh_from_db()
    assert gone.gone_at is None


def test_business_tag_assigns_the_env_node_and_untagged_stays_unassigned(world):
    src = aws_source()
    stats = run(src, cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS), ("i-2", "misc", {"team": "x"})]))
    assert stats["assigned"] == 1
    assert CloudInstance.objects.get(collected_by=src, instance_id="i-1").node == world.pay_prod
    assert CloudInstance.objects.get(collected_by=src, instance_id="i-2").node is None
    rec = ChangeRecord.objects.get(resource__name="pay-web-1")
    assert rec.changes[0]["field"] == "node" and "business=pay" in rec.changes[0]["reason"]


def test_business_tag_alone_assigns_the_line(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "x", {"business": "pay", "service": "nope"})]))
    assert CloudInstance.objects.get(collected_by=src, instance_id="i-1").node == world.pay


def test_unknown_business_code_stays_unassigned(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "x", {"business": "does-not-exist"})]))
    assert CloudInstance.objects.get(collected_by=src, instance_id="i-1").node is None


def test_explicit_rule_wins_over_tag_convention(world):
    AttributionRule.objects.create(match=RuleMatch.NAME_PREFIX, value="member-", node=world.member_prod, priority=1)
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "member-api-1", PAY_TAGS)]))
    assert CloudInstance.objects.get(collected_by=src, instance_id="i-1").node == world.member_prod


def test_manual_assignment_is_never_overwritten(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS)]))
    inst = CloudInstance.objects.get(collected_by=src, instance_id="i-1")
    inst.node = world.member_prod  # a person moved it
    inst.save()
    run(src, cloud_snapshot([("i-1", "pay-web-1", PAY_TAGS, {"state": "stopped"})]))
    inst.refresh_from_db()
    assert inst.node == world.member_prod


def test_unassigned_resource_gets_attributed_once_tagged(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "x", {})]))
    stats = run(src, cloud_snapshot([("i-1", "x", PAY_TAGS)]))
    assert stats["assigned"] == 1 and stats["updated"] == 1
    assert CloudInstance.objects.get(collected_by=src, instance_id="i-1").node == world.pay_prod


def test_rows_the_source_never_reported_are_never_marked_gone(world):
    """Seeded/manual EC2 (world.pay_ec2) isn't collected_by this source: an AWS run must not touch it."""
    src = aws_source()
    run(src, cloud_snapshot([("i-new", "x", {})]))
    world.pay_ec2.refresh_from_db()
    assert world.pay_ec2.gone_at is None and world.pay_ec2.collected_by is None


def test_empty_result_after_many_is_refused_and_nothing_is_written(world):
    src = aws_source()
    run(src, cloud_snapshot([(f"i-{n}", f"n{n}", {}) for n in range(6)]))
    before = ChangeRecord.objects.count()
    with pytest.raises(CollectError, match="沒有採到任何"):
        run(src, cloud_snapshot([]))
    assert ChangeRecord.objects.count() == before
    assert not CloudInstance.objects.filter(collected_by=src, gone_at__isnull=False).exists()


def test_allow_empty_config_lets_a_real_wipe_through(world):
    src = aws_source(config={"allow_empty": True})
    run(src, cloud_snapshot([(f"i-{n}", f"n{n}", {}) for n in range(6)]))
    assert run(src, cloud_snapshot([]))["gone"] == 6


def test_account_switch_is_refused(world):
    src = aws_source()
    run(src, cloud_snapshot([("i-1", "x", {})], account="111"))
    with pytest.raises(CollectError, match="混帳"):
        run(src, cloud_snapshot([("i-1", "x", {})], account="222"))


def test_vcenter_run_builds_clusters_hosts_vms_and_tracks_power(world):
    from .collect_helpers import vc_source

    src = vc_source()
    run(src, vc_snapshot([("u-a", "pay-vm-a", PAY_TAGS), ("u-b", "misc-vm", {})]))
    vm = VirtualMachine.objects.get(uuid="u-a")
    assert vm.hypervisor.name == "esx-sim-1" and vm.hypervisor.cluster.name == "C1"
    assert vm.node == world.pay_prod and vm.source == "vcenter"
    stats = run(src, vc_snapshot([("u-a", "pay-vm-a", PAY_TAGS, {"power_state": "off"}), ("u-b", "misc-vm", {})]))
    assert stats["updated"] == 1
    assert ChangeRecord.objects.filter(resource=vm, action="updated").get().changes[0]["new"] == "off"


def test_existing_vm_with_same_uuid_is_adopted_not_duplicated(world):
    from .collect_helpers import vc_source

    src = vc_source()
    stats = run(src, vc_snapshot([(world.pay_vm.uuid, "pay-vm", {})]))
    assert stats["created"] == 0
    assert VirtualMachine.objects.filter(uuid=world.pay_vm.uuid).count() == 1
    world.pay_vm.refresh_from_db()
    assert world.pay_vm.collected_by == src
    assert world.pay_vm.node == world.pay_stg, "adoption keeps the existing business assignment"


def test_duplicate_items_in_one_snapshot_count_once(world):
    src = aws_source()
    stats = run(src, cloud_snapshot([("i-1", "x", {}), ("i-1", "x", {})]))
    assert stats["created"] == 1


def test_two_sources_cannot_share_one_cloud_account(world):
    from apps.collect.collectors.base import ConfigError

    first = aws_source("first")
    second = aws_source("second")
    run(first, cloud_snapshot([("i-1", "x", {})], account="777"))
    with pytest.raises(ConfigError, match="已經由另一個來源採集") as err:
        run(second, cloud_snapshot([("i-1", "x", {})], account="777"))
    assert "first" not in str(err.value), "the other source isn't named (the caller may not see it)"


def test_a_vm_reported_by_another_source_is_skipped_not_stolen(world):
    from .collect_helpers import vc_source

    a, b = vc_source("vc-a"), vc_source("vc-b")
    run(a, vc_snapshot([("u-same", "vm-1", {})]))
    stats = run(b, vc_snapshot([("u-same", "vm-1-renamed", {}), ("u-b", "vm-b", {})]))
    assert stats["skipped"] == 1 and stats["created"] == 1
    vm = VirtualMachine.objects.get(uuid="u-same")
    assert vm.collected_by == a and vm.name == "vm-1"
