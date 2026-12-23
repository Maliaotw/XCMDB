"""AnsibleExecutor against a real fake host (deploy/fakehost): SSH, --check --diff, idempotency, validate.

Needs FAKEHOST_ENDPOINT=host:port and CONFIG_SSH_KEY_FILE (CI starts the container and makes the key).
"""

import os

import pytest

from apps.configmgmt.executors import AnsibleExecutor, Hooks, HostTarget, Plan

ENDPOINT = os.environ.get("FAKEHOST_ENDPOINT")
KEY = os.environ.get("CONFIG_SSH_KEY_FILE")

pytestmark = pytest.mark.skipif(not (ENDPOINT and KEY), reason="needs FAKEHOST_ENDPOINT and CONFIG_SSH_KEY_FILE")


@pytest.fixture
def host(settings):
    settings.CONFIG_SSH_KEY_FILE = KEY
    address, _, port = ENDPOINT.partition(":")
    return address, int(port or 22)


def run(plan):
    results, logs = {}, []
    AnsibleExecutor().execute(plan, Hooks(on_host=lambda r: results.__setitem__(r.key, r), on_log=logs.append))
    return results, logs


def target(host, content=None, users=None, key="h1"):
    address, port = host
    return HostTarget(key, "fake", address, port, "root", content=content, users=users)


def test_file_check_apply_and_second_apply_is_unchanged(host):
    import uuid

    dest = f"/tmp/xcmdb-test-{uuid.uuid4().hex}.conf"
    body = "listen 80;\nserver_name {{ not templated }};\n"
    dry, _ = run(Plan("file", True, [target(host, body)], dest=dest))
    assert dry["h1"].status == "changed" and "+server_name {{ not templated }};" in dry["h1"].diff
    applied, _ = run(Plan("file", False, [target(host, body)], dest=dest))
    assert applied["h1"].status == "changed"
    again, _ = run(Plan("file", False, [target(host, body)], dest=dest))
    assert again["h1"].status == "ok" and again["h1"].diff == ""
    changed, _ = run(Plan("file", True, [target(host, body.replace("80", "8080"))], dest=dest))
    assert "-listen 80;" in changed["h1"].diff and "+listen 8080;" in changed["h1"].diff


def test_users_are_created_once(host):
    import uuid

    name = "t" + uuid.uuid4().hex[:8]
    users = [{"name": name, "shell": "/bin/sh", "state": "present"}]
    first, _ = run(Plan("users", False, [target(host, users=users)]))
    assert first["h1"].status == "changed" and name in first["h1"].diff
    second, _ = run(Plan("users", False, [target(host, users=users)]))
    assert second["h1"].status == "ok"
    gone, _ = run(Plan("users", False, [target(host, users=[{**users[0], "state": "absent"}])]))
    assert gone["h1"].status == "changed"


def test_sshd_validator_refuses_a_broken_config(host):
    res, _ = run(
        Plan(
            "file",
            False,
            [target(host, "PermitRootLogin maybe\n")],
            dest="/etc/ssh/sshd_config.d/99-xcmdb-test.conf",
            mode="0600",
            validate="/usr/sbin/sshd -t -f %s",
        )
    )
    assert res["h1"].status == "failed" and "failed to validate" in res["h1"].message.lower()


def test_unreachable_host_is_reported_and_the_other_succeeds(host):
    address, port = host
    import uuid

    dest = f"/tmp/xcmdb-test-{uuid.uuid4().hex}.conf"
    plan = Plan(
        "file",
        False,
        [target(host, "a\n", key="h1"), HostTarget("h2", "down", "127.0.0.1", 1, "root", content="a\n")],
        dest=dest,
    )
    res, _ = run(plan)
    assert res["h1"].status == "changed" and res["h2"].status == "unreachable"
