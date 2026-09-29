"""SA-03: 401 without a session, 403 for the wrong role, 429 on login brute force, safe cookies."""

import pytest
from fastapi.testclient import TestClient

from app.api import security
from app.config import settings
from tests.test_api import _running_app, assert_error, login


@pytest.fixture
async def client() -> TestClient:
    return await _running_app()


async def test_writes_need_a_session(client: TestClient) -> None:
    rec_id = client.get("/api/recommendations").json()[0]["id"]
    assert_error(client.post(f"/api/recommendations/{rec_id}/approve"), 401, "UNAUTHORIZED")
    assert_error(client.post(f"/api/recommendations/{rec_id}/reject", json={}), 401, "UNAUTHORIZED")
    assert_error(client.post("/api/allocations/1/cancel"), 401, "UNAUTHORIZED")
    assert_error(client.put("/api/settings/mode", json={"mode": "auto"}), 401, "UNAUTHORIZED")
    assert_error(client.get("/api/auth/me"), 401, "UNAUTHORIZED")


async def test_wrong_role_is_forbidden(client: TestClient) -> None:
    rec_id = client.get("/api/recommendations").json()[0]["id"]
    login(client, "viewer")
    assert_error(client.post(f"/api/recommendations/{rec_id}/approve"), 403, "FORBIDDEN")
    login(client, "operator")
    assert_error(client.put("/api/settings/mode", json={"mode": "auto"}), 403, "FORBIDDEN")
    r = client.post(f"/api/recommendations/{rec_id}/reject", json={"reason": "test"})
    assert r.status_code == 200 and r.json()["actor"] == "operator"  # real user recorded, not a placeholder


async def test_login_sets_safe_cookie_and_me(client: TestClient) -> None:
    r = client.post("/api/auth/login", json={"username": "operator", "password": "operator-password-123"})
    assert r.json() == {"username": "operator", "role": "operator"}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "max-age=28800" in cookie
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY"
    assert client.get("/api/auth/me").json()["role"] == "operator"
    client.post("/api/auth/logout")
    assert_error(client.get("/api/auth/me"), 401, "UNAUTHORIZED")


async def test_bad_credentials_look_identical(client: TestClient) -> None:
    wrong_pw = client.post("/api/auth/login", json={"username": "admin", "password": "nope-nope-nope"})
    no_user = client.post("/api/auth/login", json={"username": "ghost", "password": "nope-nope-nope"})
    assert wrong_pw.json() == no_user.json()  # no username enumeration
    assert_error(wrong_pw, 401, "UNAUTHORIZED")


async def test_login_brute_force_is_rate_limited(client: TestClient) -> None:
    for _ in range(5):
        assert_error(client.post("/api/auth/login", json={"username": "admin", "password": "guess-guess"}),
                     401, "UNAUTHORIZED")
    r = client.post("/api/auth/login", json={"username": "admin", "password": "admin-password-123"})
    assert_error(r, 429, "RATE_LIMITED")  # even the right password is blocked during the lockout
    assert int(r.headers["retry-after"]) > 0


async def test_forged_and_expired_tokens_rejected(client: TestClient) -> None:
    import jwt

    attacker_key = "attacker-secret-that-is-long-enough-32b"
    forged = jwt.encode({"sub": "x", "role": "admin", "exp": 9999999999}, attacker_key, algorithm="HS256")
    client.cookies.set(security.COOKIE, forged)
    assert_error(client.get("/api/auth/me"), 401, "UNAUTHORIZED")
    client.cookies.set(security.COOKIE, security.issue_token("admin", "admin", ttl_hours=-1))
    assert_error(client.get("/api/auth/me"), 401, "UNAUTHORIZED")
    client.cookies.set(security.COOKIE, security.issue_token("admin", "superuser"))  # unknown role
    assert_error(client.get("/api/auth/me"), 401, "UNAUTHORIZED")


async def test_auth_reads_flag(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_reads", True)
    assert_error(client.get("/api/state"), 401, "UNAUTHORIZED")
    assert client.get("/api/health").status_code == 200  # health stays public
    login(client, "viewer")
    assert client.get("/api/state").status_code == 200


async def test_decisions_are_rate_limited(client: TestClient) -> None:
    login(client, "operator")
    codes = [client.post("/api/allocations/999/cancel").status_code for _ in range(31)]
    assert codes[-1] == 429 and 429 not in codes[:30]


async def test_weak_passwords_refused() -> None:
    from app.api.users import Users

    with pytest.raises(ValueError, match="at least"):
        await Users(None).upsert("bob", "short", "viewer")
    with pytest.raises(ValueError, match="role"):
        await Users(None).upsert("bob", "long-enough-password", "root")
