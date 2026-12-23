import pytest
from django.conf import settings

from apps.accounts.models import LoginLog

from .conftest import PASSWORD

pytestmark = pytest.mark.django_db

COOKIE = settings.REFRESH_COOKIE_NAME


def login(client, username, password=PASSWORD):
    return client.post("/api/v1/auth/login", {"username": username, "password": password}, format="json")


def test_login_returns_access_and_httponly_refresh_cookie(world, api):
    client = api()
    res = login(client, "ops_pay")
    assert res.status_code == 200
    assert "access" in res.json()
    cookie = res.cookies[COOKIE]
    assert cookie["httponly"]
    assert cookie["path"] == settings.REFRESH_COOKIE_PATH
    assert LoginLog.objects.filter(username="ops_pay", success=True).exists()

    me = client.get("/api/v1/me", HTTP_AUTHORIZATION=f"Bearer {res.json()['access']}")
    assert me.status_code == 200
    assert me.json()["username"] == "ops_pay"


def test_wrong_password_is_401_problem_and_logged(world, api):
    res = login(api(), "ops_pay", "nope")
    assert res.status_code == 401
    assert res["Content-Type"].startswith("application/problem+json")
    assert res.json()["detail"] == "帳號或密碼錯誤"
    assert LoginLog.objects.filter(username="ops_pay", success=False).exists()


def test_refresh_rotates_and_old_refresh_cannot_be_reused(world, api):
    client = api()
    login(client, "ops_pay")
    old = client.cookies[COOKIE].value

    res = client.post("/api/v1/auth/refresh")
    assert res.status_code == 200
    new = res.cookies[COOKIE].value
    assert new != old

    replay = api()
    replay.cookies[COOKIE] = old
    assert replay.post("/api/v1/auth/refresh").status_code == 401


def test_logout_blacklists_refresh(world, api):
    client = api()
    login(client, "ops_pay")
    token = client.cookies[COOKIE].value
    assert client.post("/api/v1/auth/logout").status_code == 204

    again = api()
    again.cookies[COOKIE] = token
    assert again.post("/api/v1/auth/refresh").status_code == 401


def test_refresh_without_cookie_is_401(api, db):
    assert api().post("/api/v1/auth/refresh").status_code == 401


def test_bad_bearer_token_is_401(api, db):
    res = api().get("/api/v1/me", HTTP_AUTHORIZATION="Bearer not-a-token")
    assert res.status_code == 401
    assert res.json()["status"] == 401


def test_a_reused_refresh_is_refused_but_does_not_delete_the_browsers_newer_cookie(world, api):
    """Review (phase 6): two tabs refreshing at once, or a reload mid-refresh, sent the old cookie once
    more; the 401 also deleted the cookie, so the winner's new one was gone and both tabs logged out."""
    client = api()
    login(client, "ops_pay")
    old = client.cookies[COOKIE].value
    assert client.post("/api/v1/auth/refresh").status_code == 200

    loser = api()
    loser.cookies[COOKIE] = old
    res = loser.post("/api/v1/auth/refresh")
    assert res.status_code == 401
    assert COOKIE not in res.cookies  # no Set-Cookie that would wipe the newer cookie

    garbage = api()
    garbage.cookies[COOKIE] = "not-a-token"
    res = garbage.post("/api/v1/auth/refresh")
    assert res.status_code == 401 and res.cookies[COOKIE].value == ""  # a broken cookie is still cleared
