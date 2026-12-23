"""API Token 和速率限制 (第三期)."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import ApiToken
from apps.audit.models import AuditLog

pytestmark = pytest.mark.django_db


def make_token(api, user, **kw):
    body = {"name": "ci", "codes": ["resource.view"], "expires_in_days": 7} | kw
    res = api(user).post("/api/v1/me/tokens", body)
    assert res.status_code == 201, res.json()
    return res.json()


def with_token(raw):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Token {raw}")
    return client


def names(res):
    return {r["name"] for r in res.json()["results"]}


def test_token_is_shown_once_and_stored_hashed(world, api):
    created = make_token(api, world.users.ops_pay)
    raw = created["token"]
    assert raw.startswith("xcmdb_") and created["prefix"] in raw
    row = ApiToken.objects.get()
    assert raw not in (row.digest, row.prefix) and len(row.digest) == 64
    listed = api(world.users.ops_pay).get("/api/v1/me/tokens").json()
    assert "token" not in listed[0]
    assert AuditLog.objects.filter(action="token_create").exists()


def test_token_reads_like_its_owner(world, api):
    raw = make_token(api, world.users.ops_pay)["token"]
    got = names(with_token(raw).get("/api/v1/resources?page_size=100"))
    assert got and all(n.startswith("pay-") for n in got)


def test_token_only_has_the_codes_it_was_issued_for(world, api):
    raw = make_token(api, world.users.ops_pay, codes=["resource.view"])["token"]
    client = with_token(raw)
    res = client.patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": "via token"})
    assert res.status_code == 403  # owner may change, the token may not
    assert client.get("/api/v1/jobs").status_code == 403
    perms = client.get("/api/v1/me/permissions").json()
    assert perms["codes"] == ["resource.view"]


def test_token_limited_to_a_subtree(world, api):
    raw = make_token(api, world.users.viewer, node=world.pay_prod.pk)["token"]
    got = names(with_token(raw).get("/api/v1/resources?page_size=100"))
    assert got == {"pay-srv", "pay-ec2", "pay-db"}


def test_token_writes_are_audited_as_token(world, api):
    raw = make_token(api, world.users.ops_pay, codes=["resource.view", "resource.change"])["token"]
    assert with_token(raw).patch(f"/api/v1/resources/{world.pay_srv.pk}", {"remark": "x"}).status_code == 200
    assert AuditLog.objects.get(action="update").via == "token"


def test_cannot_issue_codes_you_dont_have(world, api):
    res = api(world.users.ops_pay).post("/api/v1/me/tokens", {"name": "x", "codes": ["rbac.change"]})
    assert res.status_code == 400 and "codes" in res.json()["errors"]
    res = api(world.users.ops_pay).post(
        "/api/v1/me/tokens", {"name": "x", "codes": ["resource.view"], "node": world.member.pk}
    )
    assert res.status_code == 400  # a node you can't see


@pytest.mark.parametrize("state", ["expired", "revoked", "garbage"])
def test_dead_tokens_are_401(world, api, state):
    raw = make_token(api, world.users.ops_pay)["token"]
    if state == "expired":
        ApiToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    elif state == "revoked":
        pk = ApiToken.objects.get().pk
        assert api(world.users.ops_pay).delete(f"/api/v1/me/tokens/{pk}").status_code == 204
    else:
        raw = raw[:-4] + "AAAA"
    assert with_token(raw).get("/api/v1/resources").status_code == 401


def test_a_token_cannot_manage_tokens(world, api):
    raw = make_token(api, world.users.ops_pay)["token"]
    client = with_token(raw)
    assert client.get("/api/v1/me/tokens").status_code == 403
    assert client.post("/api/v1/me/tokens", {"name": "more", "codes": ["resource.view"]}).status_code == 403


def test_you_only_see_and_revoke_your_own_tokens(world, api):
    make_token(api, world.users.ops_pay)
    pk = ApiToken.objects.get().pk
    assert api(world.users.admin).get("/api/v1/me/tokens").json() == []
    assert api(world.users.admin).delete(f"/api/v1/me/tokens/{pk}").status_code == 404


def test_expiry_is_bounded(world, api):
    res = api(world.users.ops_pay).post(
        "/api/v1/me/tokens", {"name": "x", "codes": ["resource.view"], "expires_in_days": 999}
    )
    assert res.status_code == 400


def test_api_is_rate_limited_per_user(world, api, settings):
    from django.core.cache import cache
    from rest_framework.throttling import UserRateThrottle

    cache.clear()
    old = UserRateThrottle.THROTTLE_RATES
    UserRateThrottle.THROTTLE_RATES = {**old, "user": "3/min"}
    try:
        client = api(world.users.ops_pay)
        codes = [client.get("/api/v1/me").status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        assert api(world.users.viewer).get("/api/v1/me").status_code == 200  # another user's own bucket
    finally:
        UserRateThrottle.THROTTLE_RATES = old
        cache.clear()
