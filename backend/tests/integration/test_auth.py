import base64
import hashlib
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import create_user, csrf_headers

from vivacode import create_user as create_user_cli
from vivacode.api.deps import require_roles
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.main import create_app
from vivacode.models.users import User
from vivacode.services import auth as auth_service
from vivacode.services.passwords import get_common_passwords, get_dummy_password_hash, hash_password


def _decode_jwt_payload(token: str) -> dict[str, object]:
    parts = token.split(".")
    assert len(parts) == 3
    padded = parts[1] + "=" * (-len(parts[1]) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))


def _get_set_cookies(response_headers: object, name: str) -> list[str]:
    get_list = getattr(response_headers, "get_list", None)
    assert callable(get_list)
    return [
        header for header in get_list("set-cookie") if header.lower().startswith(f"{name.lower()}=")
    ]


def test_login_ok_sets_session_cookie_and_returns_me(
    client: TestClient,
    db_session: Session,
) -> None:
    user = create_user(
        db_session,
        email="dr.lan@example.edu",
        password="Correct-Horse-Battery-99!",
        role="lecturer",
        display_name="Dr Lan",
        failed_logins=3,
    )
    headers = csrf_headers(client)

    response = client.post(
        "/api/v1/auth/login",
        json={"email": "  DR.LAN@Example.EDU  ", "password": "Correct-Horse-Battery-99!"},
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json() == {
        "id": str(user.id),
        "email": "dr.lan@example.edu",
        "display_name": "Dr Lan",
        "role": "lecturer",
        "notification_prefs": {
            "invite_accepted": True,
            "viva_submitted": True,
        },
    }

    set_cookies = _get_set_cookies(response.headers, auth_service.SESSION_COOKIE_NAME)
    assert len(set_cookies) == 1
    cookie_header = set_cookies[0].lower()
    assert "httponly" in cookie_header
    assert "secure" in cookie_header
    assert "samesite=lax" in cookie_header
    assert "path=/" in cookie_header
    assert f"max-age={auth_service.SESSION_TTL_SECONDS}" in cookie_header

    session_token = client.cookies.get(auth_service.SESSION_COOKIE_NAME)
    assert session_token is not None
    claims = _decode_jwt_payload(session_token)
    assert claims["role"] == "lecturer"
    assert isinstance(claims["exp"], int)
    assert claims["exp"] > int(datetime.now(UTC).timestamp())

    db_session.refresh(user)
    assert user.failed_logins == 0
    assert user.locked_until is None
    assert user.last_login_at is not None


def test_cookie_secure_false_omits_secure_attribute_on_both_cookies(
    test_settings: Settings,
    db_session: Session,
) -> None:
    create_user(
        db_session,
        email="local@example.edu",
        password="Correct-Horse-Battery-99!",
    )
    local_settings = test_settings.model_copy(update={"cookie_secure": False})
    app = create_app(settings=local_settings)

    from vivacode.db import get_session

    app.dependency_overrides[get_session] = lambda: db_session
    try:
        with TestClient(app, base_url="http://testserver") as http_client:
            me_resp = http_client.get("/api/v1/me")
            assert me_resp.status_code == 401
            csrf_cookies = _get_set_cookies(me_resp.headers, auth_service.CSRF_COOKIE_NAME)
            assert len(csrf_cookies) == 1
            assert "secure" not in csrf_cookies[0].lower()
            assert "httponly" not in csrf_cookies[0].lower()

            csrf_token = http_client.cookies.get(auth_service.CSRF_COOKIE_NAME)
            assert csrf_token
            login_resp = http_client.post(
                "/api/v1/auth/login",
                json={"email": "local@example.edu", "password": "Correct-Horse-Battery-99!"},
                headers={"Origin": "http://localhost:3000", "X-CSRF-Token": csrf_token},
            )
            assert login_resp.status_code == 200
            session_cookies = _get_set_cookies(login_resp.headers, auth_service.SESSION_COOKIE_NAME)
            assert len(session_cookies) == 1
            assert "secure" not in session_cookies[0].lower()
            assert "httponly" in session_cookies[0].lower()
    finally:
        app.dependency_overrides.clear()


def test_login_wrong_password_counts_tries_locks_and_blocks_even_correct_password(
    client: TestClient,
    db_session: Session,
) -> None:
    user = create_user(
        db_session,
        email="student1@example.edu",
        password="Correct-Horse-Battery-99!",
        role="student",
    )
    headers = csrf_headers(client)

    expected_messages = [
        "4 tries left",
        "3 tries left",
        "2 tries left",
        "1 try left",
    ]
    for idx, snippet in enumerate(expected_messages, start=1):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "student1@example.edu", "password": "wrong-password"},
            headers=headers,
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "unauthenticated"
        assert snippet in resp.json()["error"]["message"]
        db_session.refresh(user)
        assert user.failed_logins == idx

    fifth = client.post(
        "/api/v1/auth/login",
        json={"email": "student1@example.edu", "password": "wrong-password"},
        headers=headers,
    )
    assert fifth.status_code == 429
    assert fifth.json()["error"]["code"] == "rate_limited"
    assert fifth.headers.get("Retry-After") == "60"
    db_session.refresh(user)
    assert user.failed_logins == 5
    assert user.locked_until is not None

    while_locked_correct = client.post(
        "/api/v1/auth/login",
        json={"email": "student1@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=headers,
    )
    assert while_locked_correct.status_code == 429
    assert while_locked_correct.json()["error"]["code"] == "rate_limited"
    retry_after = int(while_locked_correct.headers["Retry-After"])
    assert 1 <= retry_after <= 60


def test_login_after_lock_expires_resets_failure_window(
    client: TestClient,
    db_session: Session,
) -> None:
    user = create_user(
        db_session,
        email="expired-lock@example.edu",
        password="Correct-Horse-Battery-99!",
        failed_logins=5,
        locked_until=datetime.now(UTC) - timedelta(seconds=1),
    )
    headers = csrf_headers(client)

    wrong_after_expiry = client.post(
        "/api/v1/auth/login",
        json={"email": "expired-lock@example.edu", "password": "wrong-password"},
        headers=headers,
    )
    assert wrong_after_expiry.status_code == 401
    assert "4 tries left" in wrong_after_expiry.json()["error"]["message"]
    db_session.refresh(user)
    assert user.failed_logins == 1
    assert user.locked_until is None


def test_login_unknown_and_known_email_have_identical_six_attempt_sequence(
    client: TestClient,
    db_session: Session,
) -> None:
    create_user(
        db_session,
        email="known-parity@example.edu",
        password="Correct-Horse-Battery-99!",
    )
    headers = csrf_headers(client)

    def _run_six_attempts(email: str) -> list[tuple[int, str, str, str | None]]:
        results: list[tuple[int, str, str, str | None]] = []
        for _ in range(6):
            resp = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "Some-Wrong-Password-123!"},
                headers=headers,
            )
            body = resp.json()
            results.append(
                (
                    resp.status_code,
                    body["error"]["code"],
                    body["error"]["message"],
                    resp.headers.get("Retry-After"),
                )
            )
        return results

    known_results = _run_six_attempts("known-parity@example.edu")
    unknown_results = _run_six_attempts("unknown-parity@example.edu")

    assert [r[0] for r in known_results] == [401, 401, 401, 401, 429, 429]
    assert [r[0] for r in unknown_results] == [401, 401, 401, 401, 429, 429]
    assert [r[1] for r in known_results] == [r[1] for r in unknown_results]
    # First 5 attempts have identical message wording and Retry-After ("60" on 5th)
    assert known_results[:5] == unknown_results[:5]
    assert known_results[4][3] == "60"
    assert unknown_results[4][3] == "60"
    # 6th attempt (already locked) has identical message and valid Retry-After in 1..60
    assert known_results[5][2] == unknown_results[5][2]
    assert 1 <= int(known_results[5][3] or "0") <= 60
    assert 1 <= int(unknown_results[5][3] or "0") <= 60


def test_login_locked_path_calls_dummy_hasher(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_user(
        db_session,
        email="locked-spy@example.edu",
        password="Correct-Horse-Battery-99!",
        failed_logins=5,
        locked_until=datetime.now(UTC) + timedelta(seconds=60),
    )
    verified_hashes: list[str] = []
    orig_verify = auth_service.verify_password

    def _spy_verify(password: str, password_hash: str) -> bool:
        verified_hashes.append(password_hash)
        return orig_verify(password, password_hash)

    monkeypatch.setattr(auth_service, "verify_password", _spy_verify)
    headers = csrf_headers(client)

    # Known locked account runs dummy Argon2 verify
    known_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "locked-spy@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=headers,
    )
    assert known_resp.status_code == 429
    assert verified_hashes == [get_dummy_password_hash()]

    # Lock an unknown email via 5 wrong tries, then verify 6th locked attempt also calls dummy hash
    verified_hashes.clear()
    for _ in range(5):
        client.post(
            "/api/v1/auth/login",
            json={"email": "unknown-locked-spy@example.edu", "password": "wrong-password"},
            headers=headers,
        )
    verified_hashes.clear()
    unknown_locked_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "unknown-locked-spy@example.edu", "password": "wrong-password"},
        headers=headers,
    )
    assert unknown_locked_resp.status_code == 429
    assert verified_hashes == [get_dummy_password_hash()]


def test_login_correct_password_on_fifth_attempt_succeeds_and_resets_counters(
    client: TestClient,
    db_session: Session,
) -> None:
    user = create_user(
        db_session,
        email="fifth-try@example.edu",
        password="Correct-Horse-Battery-99!",
    )
    headers = csrf_headers(client)

    for _ in range(4):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "fifth-try@example.edu", "password": "wrong-password"},
            headers=headers,
        )
        assert resp.status_code == 401

    fifth_correct = client.post(
        "/api/v1/auth/login",
        json={"email": "fifth-try@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=headers,
    )
    assert fifth_correct.status_code == 200
    assert client.cookies.get(auth_service.SESSION_COOKIE_NAME) is not None

    db_session.refresh(user)
    assert user.failed_logins == 0
    assert user.locked_until is None
    assert user.last_login_at is not None


def test_login_concurrent_wrong_attempts_enforce_five_attempt_cap_and_no_lost_updates(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    with session_factory() as setup_session:
        user = User(
            email="concurrent-cap@example.edu",
            password_hash=hash_password("Correct-Horse-Battery-99!"),
            role="student",
            display_name="Concurrent User",
        )
        setup_session.add(user)
        setup_session.commit()
        user_id = user.id

    counter_lock = threading.Lock()
    real_verify_calls = 0
    dummy_verify_calls = 0
    orig_verify_and_update = auth_service.verify_and_update_password
    orig_verify = auth_service.verify_password

    def _spy_verify_and_update(password: str, password_hash: str) -> tuple[bool, str | None]:
        nonlocal real_verify_calls
        with counter_lock:
            real_verify_calls += 1
        return orig_verify_and_update(password, password_hash)

    def _spy_verify(password: str, password_hash: str) -> bool:
        nonlocal dummy_verify_calls
        with counter_lock:
            dummy_verify_calls += 1
        return orig_verify(password, password_hash)

    monkeypatch.setattr(auth_service, "verify_and_update_password", _spy_verify_and_update)
    monkeypatch.setattr(auth_service, "verify_password", _spy_verify)

    num_threads = 10
    start_barrier = threading.Barrier(num_threads, timeout=10.0)
    results: list[tuple[str, str]] = []
    unexpected_errors: list[BaseException] = []

    def _worker() -> None:
        with session_factory() as thread_session:
            try:
                start_barrier.wait(timeout=10.0)
                auth_service.authenticate_login(
                    thread_session,
                    "concurrent-cap@example.edu",
                    "wrong-password",
                )
            except AppError as exc:
                with counter_lock:
                    results.append((exc.code, exc.message))
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                with counter_lock:
                    unexpected_errors.append(exc)

    try:
        threads = [threading.Thread(target=_worker) for _ in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)
            assert not t.is_alive()

        assert unexpected_errors == []
        unauth = [msg for code, msg in results if code == "unauthenticated"]
        rate_limited = [msg for code, msg in results if code == "rate_limited"]
        assert len(unauth) == 4
        assert len(rate_limited) == 6
        for expected in ("4 tries left", "3 tries left", "2 tries left", "1 try left"):
            assert any(expected in msg for msg in unauth)

        assert real_verify_calls <= 5
        assert real_verify_calls == 5
        assert dummy_verify_calls == 5

        with session_factory() as check_session:
            refreshed = check_session.get(User, user_id)
            assert refreshed is not None
            assert refreshed.failed_logins == 5
            assert refreshed.locked_until is not None
        assert db_engine.pool.checkedout() == 0
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_login_fifteen_parallel_attempts_do_not_exhaust_pool(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    with session_factory() as setup_session:
        user = User(
            email="pool-check@example.edu",
            password_hash=hash_password("Correct-Horse-Battery-99!"),
            role="student",
            display_name="Pool User",
        )
        setup_session.add(user)
        setup_session.commit()

    num_threads = 15
    checkedout_during_argon2: list[int] = []

    def _record_checkedout() -> None:
        checkedout_during_argon2.append(db_engine.pool.checkedout())

    argon2_barrier = threading.Barrier(num_threads, action=_record_checkedout, timeout=10.0)
    orig_verify = auth_service.verify_password
    orig_verify_and_update = auth_service.verify_and_update_password

    def _barrier_verify(password: str, password_hash: str) -> bool:
        argon2_barrier.wait(timeout=10.0)
        return orig_verify(password, password_hash)

    def _barrier_verify_and_update(password: str, password_hash: str) -> tuple[bool, str | None]:
        argon2_barrier.wait(timeout=10.0)
        return orig_verify_and_update(password, password_hash)

    monkeypatch.setattr(auth_service, "verify_password", _barrier_verify)
    monkeypatch.setattr(auth_service, "verify_and_update_password", _barrier_verify_and_update)

    err_lock = threading.Lock()
    unexpected_errors: list[BaseException] = []
    app_error_codes: list[str] = []

    def _worker() -> None:
        with session_factory() as thread_session:
            try:
                auth_service.authenticate_login(
                    thread_session,
                    "pool-check@example.edu",
                    "wrong-password",
                )
            except AppError as exc:
                with err_lock:
                    app_error_codes.append(exc.code)
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                with err_lock:
                    unexpected_errors.append(exc)

    try:
        threads = [threading.Thread(target=_worker) for _ in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15.0)
            assert not t.is_alive()

        assert unexpected_errors == []
        assert len(app_error_codes) == num_threads
        assert checkedout_during_argon2 == [0]
        assert db_engine.pool.checkedout() == 0
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_get_me_signed_out_returns_401_and_signed_in_renews_sliding_cookie(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    signed_out = client.get("/api/v1/me")
    assert signed_out.status_code == 401
    assert signed_out.json()["error"]["code"] == "unauthenticated"

    user = create_user(
        db_session,
        email="tutor@example.edu",
        password="Correct-Horse-Battery-99!",
        role="tutor",
        display_name="Tutor An",
    )
    older_time = datetime.now(UTC) - timedelta(hours=2)
    older_token = auth_service.create_session_token(user, test_settings, now=older_time)
    old_exp = _decode_jwt_payload(older_token)["exp"]
    assert isinstance(old_exp, int)

    client.cookies.set(auth_service.SESSION_COOKIE_NAME, older_token, domain="testserver.local")
    me_resp = client.get("/api/v1/me")
    assert me_resp.status_code == 200
    assert me_resp.json() == {
        "id": str(user.id),
        "email": "tutor@example.edu",
        "display_name": "Tutor An",
        "role": "tutor",
        "notification_prefs": {
            "invite_accepted": True,
            "viva_submitted": True,
        },
    }

    renewed_cookies = _get_set_cookies(me_resp.headers, auth_service.SESSION_COOKIE_NAME)
    assert len(renewed_cookies) == 1
    new_token = client.cookies.get(auth_service.SESSION_COOKIE_NAME, domain="testserver.local")
    assert new_token is not None
    new_exp = _decode_jwt_payload(new_token)["exp"]
    assert isinstance(new_exp, int)
    assert new_exp > old_exp


def test_logout_revokes_server_session_clears_cookie_and_is_idempotent(
    client: TestClient,
    db_session: Session,
) -> None:
    user = create_user(
        db_session,
        email="logout-user@example.edu",
        password="Correct-Horse-Battery-99!",
    )
    headers = csrf_headers(client)
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "logout-user@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=headers,
    )
    assert login_resp.status_code == 200
    old_cookie = client.cookies.get(auth_service.SESSION_COOKIE_NAME)
    assert old_cookie is not None

    logout_resp = client.post("/api/v1/auth/logout", headers=headers)
    assert logout_resp.status_code == 204
    assert logout_resp.content == b""

    cleared_headers = _get_set_cookies(logout_resp.headers, auth_service.SESSION_COOKIE_NAME)
    assert len(cleared_headers) == 1
    cleared_lower = cleared_headers[0].lower()
    assert "httponly" in cleared_lower
    assert "secure" in cleared_lower
    assert "samesite=lax" in cleared_lower
    assert "path=/" in cleared_lower
    assert "max-age=0" in cleared_lower

    db_session.refresh(user)
    assert user.session_version == 1

    # Replaying the old JWT must fail even if a client kept it
    client.cookies.set(auth_service.SESSION_COOKIE_NAME, old_cookie, domain="testserver.local")
    replay_resp = client.get("/api/v1/me")
    assert replay_resp.status_code == 401
    assert replay_resp.json()["error"]["code"] == "unauthenticated"

    # Logout with an invalid/expired cookie still returns 204 and clears the cookie
    client.cookies.set(
        auth_service.SESSION_COOKIE_NAME,
        "not-a-valid-jwt",
        domain="testserver.local",
    )
    second_logout = client.post("/api/v1/auth/logout", headers=headers)
    assert second_logout.status_code == 204


def test_csrf_cookie_bootstrap_on_401_and_404_and_not_overwritten(client: TestClient) -> None:
    r401 = client.get("/api/v1/me")
    assert r401.status_code == 401
    csrf_401 = _get_set_cookies(r401.headers, auth_service.CSRF_COOKIE_NAME)
    assert len(csrf_401) == 1
    assert "httponly" not in csrf_401[0].lower()
    assert "samesite=lax" in csrf_401[0].lower()
    assert "path=/" in csrf_401[0].lower()
    assert "secure" in csrf_401[0].lower()

    # Subsequent request with csrf_token cookie must not reissue it
    r404 = client.get("/api/v1/does-not-exist")
    assert r404.status_code == 404
    assert _get_set_cookies(r404.headers, auth_service.CSRF_COOKIE_NAME) == []

    # Clear cookies and verify 404 also sets csrf_token on a fresh client
    client.cookies.clear()
    r404_fresh = client.get("/api/v1/does-not-exist")
    assert r404_fresh.status_code == 404
    assert len(_get_set_cookies(r404_fresh.headers, auth_service.CSRF_COOKIE_NAME)) == 1


def test_csrf_and_origin_validation_on_mutating_routes(
    client: TestClient,
    db_session: Session,
) -> None:
    create_user(
        db_session,
        email="csrf-check@example.edu",
        password="Correct-Horse-Battery-99!",
    )
    valid_headers = csrf_headers(client)

    # Missing Origin
    r_no_origin = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf-check@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers={"X-CSRF-Token": valid_headers["X-CSRF-Token"]},
    )
    assert r_no_origin.status_code == 403
    assert r_no_origin.json()["error"]["code"] == "csrf_failed"

    # Wrong Origin
    r_bad_origin = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf-check@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers={
            "Origin": "https://evil.example.com",
            "X-CSRF-Token": valid_headers["X-CSRF-Token"],
        },
    )
    assert r_bad_origin.status_code == 403
    assert r_bad_origin.json()["error"]["code"] == "csrf_failed"

    # Missing X-CSRF-Token header
    r_no_header = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf-check@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers={"Origin": "http://localhost:3000"},
    )
    assert r_no_header.status_code == 403
    assert r_no_header.json()["error"]["code"] == "csrf_failed"

    # Mismatched X-CSRF-Token header
    r_wrong_header = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf-check@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": "wrong-token"},
    )
    assert r_wrong_header.status_code == 403
    assert r_wrong_header.json()["error"]["code"] == "csrf_failed"

    # Missing csrf_token cookie
    saved_csrf = client.cookies.get(auth_service.CSRF_COOKIE_NAME)
    client.cookies.delete(auth_service.CSRF_COOKIE_NAME)
    r_no_cookie = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": saved_csrf or "abc"},
    )
    assert r_no_cookie.status_code == 403
    assert r_no_cookie.json()["error"]["code"] == "csrf_failed"


def test_csrf_non_ascii_origin_and_token_return_403_csrf_failed(client: TestClient) -> None:
    valid_headers = csrf_headers(client)
    csrf_tok = valid_headers["X-CSRF-Token"]

    r_non_ascii_origin = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf-check@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=[
            (b"origin", b"https://\xe9.example.com"),
            (b"x-csrf-token", csrf_tok.encode("ascii")),
        ],
    )
    assert r_non_ascii_origin.status_code == 403
    assert r_non_ascii_origin.json()["error"]["code"] == "csrf_failed"

    r_non_ascii_token = client.post(
        "/api/v1/auth/login",
        json={"email": "csrf-check@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=[
            (b"origin", b"http://localhost:3000"),
            (b"x-csrf-token", b"bad-\xe9-token"),
        ],
    )
    assert r_non_ascii_token.status_code == 403
    assert r_non_ascii_token.json()["error"]["code"] == "csrf_failed"


def test_require_roles_returns_401_unauthenticated_and_404_for_wrong_role(
    client: TestClient,
    db_session: Session,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    @app.get("/api/v1/_test/lecturer-only")
    def _lecturer_only(
        user: Annotated[User, Depends(require_roles("lecturer"))],
    ) -> dict[str, str]:
        return {"role": user.role}

    assert client.get("/api/v1/_test/lecturer-only").status_code == 401

    headers = csrf_headers(client)
    for role in ("student", "tutor", "lecturer"):
        email = f"{role}@example.edu"
        create_user(db_session, email=email, password="Correct-Horse-Battery-99!", role=role)
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "Correct-Horse-Battery-99!"},
            headers=headers,
        )
        assert login_resp.status_code == 200

        resp = client.get("/api/v1/_test/lecturer-only")
        if role == "lecturer":
            assert resp.status_code == 200
            assert resp.json() == {"role": "lecturer"}
        else:
            assert resp.status_code == 404
            assert resp.json()["error"]["code"] == "not_found"


def test_user_db_constraints_enforce_role_and_lowercase_unique_email(
    db_session: Session,
) -> None:
    create_user(db_session, email="unique@example.edu")

    bad_role = User(
        email="badrole@example.edu",
        password_hash=None,
        role="admin",
        display_name="Bad Role",
    )
    db_session.add(bad_role)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    upper_email = User(
        email="UPPER@example.edu",
        password_hash=None,
        role="student",
        display_name="Upper Email",
    )
    db_session.add(upper_email)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    dup_email = User(
        email="unique@example.edu",
        password_hash=None,
        role="student",
        display_name="Duplicate",
    )
    db_session.add(dup_email)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_create_user_cli_creates_account_and_enforces_password_rules(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter(["Correct-Horse-Battery-99!", "Correct-Horse-Battery-99!"])
    monkeypatch.setattr(create_user_cli.getpass, "getpass", lambda _prompt="": next(answers))

    exit_code = create_user_cli.run_create_user(
        ["--role", "lecturer", "--email", "CLI.Lecturer@Example.EDU", "--name", "CLI Lecturer"],
        session=db_session,
    )
    assert exit_code == 0

    headers = csrf_headers(client)
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "cli.lecturer@example.edu", "password": "Correct-Horse-Battery-99!"},
        headers=headers,
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "lecturer"

    # --password argument must be rejected
    with pytest.raises(SystemExit) as exc_info:
        create_user_cli.run_create_user(
            ["--role", "lecturer", "--password", "nope"],
            session=db_session,
        )
    assert exc_info.value.code != 0

    # Common password rejected
    common_pw = next(iter(get_common_passwords()))
    common_answers = iter([common_pw, common_pw])
    monkeypatch.setattr(create_user_cli.getpass, "getpass", lambda _prompt="": next(common_answers))
    assert (
        create_user_cli.run_create_user(
            ["--role", "lecturer", "--email", "common@example.edu", "--name", "Common"],
            session=db_session,
        )
        == 1
    )

    # Mismatched password confirmation rejected
    mismatch_answers = iter(["Correct-Horse-Battery-99!", "Different-Password-99!"])
    monkeypatch.setattr(
        create_user_cli.getpass, "getpass", lambda _prompt="": next(mismatch_answers)
    )
    assert (
        create_user_cli.run_create_user(
            ["--role", "lecturer", "--email", "mismatch@example.edu", "--name", "Mismatch"],
            session=db_session,
        )
        == 1
    )


def test_auth_logs_never_leak_emails_passwords_or_tokens(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_email = "privacy-check-user@example.edu"
    secret_password = "Super-Secret-Passphrase-99!"
    user = create_user(db_session, email=secret_email, password=secret_password)
    headers = csrf_headers(client)
    csrf_tok = headers["X-CSRF-Token"]

    with caplog.at_level(logging.DEBUG, logger="vivacode"):
        client.post(
            "/api/v1/auth/login",
            json={"email": "unknown-leak@example.edu", "password": secret_password},
            headers=headers,
        )
        client.post(
            "/api/v1/auth/login",
            json={"email": secret_email, "password": "Wrong-Password-Sentinel!"},
            headers=headers,
        )
        login_ok = client.post(
            "/api/v1/auth/login",
            json={"email": secret_email, "password": secret_password},
            headers=headers,
        )
        assert login_ok.status_code == 200
        session_tok = client.cookies.get(auth_service.SESSION_COOKIE_NAME) or ""
        client.get("/api/v1/me")
        client.post("/api/v1/auth/logout", headers=headers)

    unknown_sha256 = hashlib.sha256(b"unknown-leak@example.edu").hexdigest()
    forbidden = [
        secret_email,
        "unknown-leak@example.edu",
        unknown_sha256,
        secret_password,
        "Wrong-Password-Sentinel!",
        csrf_tok,
        session_tok,
    ]
    for item in forbidden:
        assert item
        assert item not in caplog.text
        for record in caplog.records:
            assert item not in record.getMessage()
            assert item not in repr(record.args)
            assert item not in (record.exc_text or "")

    assert any(
        "Failed login" in r.getMessage() and str(user.id) in r.getMessage() for r in caplog.records
    )


def test_login_known_and_unknown_email_match_after_sixteen_minutes(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_user(
        db_session,
        email="known-clock@example.edu",
        password="Correct-Horse-Battery-99!",
    )
    current = [datetime(2026, 11, 26, 10, 0, tzinfo=UTC)]
    monkeypatch.setattr(auth_service, "_utc_now", lambda: current[0])
    headers = csrf_headers(client)

    def _attempt(email: str) -> tuple[int, str, str, str | None]:
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "Some-Wrong-Password-123!"},
            headers=headers,
        )
        body = resp.json()
        return (
            resp.status_code,
            body["error"]["code"],
            body["error"]["message"],
            resp.headers.get("Retry-After"),
        )

    # Attempt 1 before the 16-minute gap
    first_known = _attempt("known-clock@example.edu")
    first_unknown = _attempt("unknown-clock@example.edu")
    assert first_known == first_unknown
    assert first_known[0] == 401
    assert "4 tries left" in first_known[2]

    # Advance 16 minutes without sleeping: neither account decays
    current[0] += timedelta(minutes=16)
    known_seq = [first_known]
    unknown_seq = [first_unknown]
    for _ in range(5):
        current[0] += timedelta(seconds=1)
        known_seq.append(_attempt("known-clock@example.edu"))
        unknown_seq.append(_attempt("unknown-clock@example.edu"))

    assert known_seq == unknown_seq
    assert [r[0] for r in known_seq] == [401, 401, 401, 401, 429, 429]
    assert "3 tries left" in known_seq[1][2]
    assert "2 tries left" in known_seq[2][2]
    assert "1 try left" in known_seq[3][2]
    assert known_seq[4][3] == "60"
    assert known_seq[5][3] == "59"

    # After the 60s lock expires, both reset identically to 4 tries left
    current[0] += timedelta(seconds=61)
    after_known = _attempt("known-clock@example.edu")
    after_unknown = _attempt("unknown-clock@example.edu")
    assert after_known == after_unknown
    assert after_known[0] == 401
    assert "4 tries left" in after_known[2]


def test_login_phase3_reloads_refreshed_state_under_lock(
    db_engine: Engine,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    password = "Correct-Horse-Battery-99!"
    upgraded_hash = hash_password(password)

    with session_factory() as setup_session:
        user = User(
            email="phase3-refresh@example.edu",
            password_hash=hash_password(password),
            role="student",
            display_name="Phase3 User",
            session_version=1,
        )
        setup_session.add(user)
        setup_session.commit()
        user_id = user.id

    orig_verify = auth_service.verify_and_update_password

    def _mutate_during_argon2(pw: str, pw_hash: str) -> tuple[bool, str | None]:
        valid, _ = orig_verify(pw, pw_hash)
        assert valid is True
        with session_factory() as other_session:
            other_user = other_session.get(User, user_id)
            assert other_user is not None
            other_user.failed_logins = 5
            other_user.locked_until = datetime.now(UTC) + timedelta(seconds=60)
            other_user.session_version = 4
            other_session.commit()
        return True, upgraded_hash

    monkeypatch.setattr(auth_service, "verify_and_update_password", _mutate_during_argon2)

    try:
        with session_factory() as login_session:
            signed_in = auth_service.authenticate_login(
                login_session,
                "phase3-refresh@example.edu",
                password,
            )
            assert signed_in.session_version == 4
            assert signed_in.failed_logins == 0
            assert signed_in.locked_until is None
            assert signed_in.password_hash == upgraded_hash

            jwt_token = auth_service.create_session_token(signed_in, test_settings)
            assert _decode_jwt_payload(jwt_token)["sv"] == 4

        with session_factory() as check_session:
            persisted = check_session.get(User, user_id)
            assert persisted is not None
            assert persisted.session_version == 4
            assert persisted.failed_logins == 0
            assert persisted.locked_until is None
            assert persisted.password_hash == upgraded_hash
            assert persisted.last_login_at is not None
    finally:
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_login_phase3_password_changed_mid_flight_rejects_without_reset_or_rehash(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    old_password = "Correct-Horse-Battery-99!"
    concurrent_new_hash = hash_password("Brand-New-Password-123!")
    locked_ts = datetime.now(UTC) + timedelta(seconds=60)

    with session_factory() as setup_session:
        user = User(
            email="phase3-pw-changed@example.edu",
            password_hash=hash_password(old_password),
            role="student",
            display_name="Changed PW User",
            session_version=1,
        )
        setup_session.add(user)
        setup_session.commit()
        user_id = user.id

    orig_verify = auth_service.verify_and_update_password

    def _change_password_during_argon2(pw: str, pw_hash: str) -> tuple[bool, str | None]:
        valid, _ = orig_verify(pw, pw_hash)
        assert valid is True
        with session_factory() as other_session:
            other_user = other_session.get(User, user_id)
            assert other_user is not None
            other_user.password_hash = concurrent_new_hash
            other_user.failed_logins = 5
            other_user.locked_until = locked_ts
            other_user.session_version = 4
            other_session.commit()
        return True, "$argon2id$rehashed-should-be-skipped"

    monkeypatch.setattr(
        auth_service,
        "verify_and_update_password",
        _change_password_during_argon2,
    )

    try:
        with session_factory() as login_session:
            with pytest.raises(AppError) as exc_info:
                auth_service.authenticate_login(
                    login_session,
                    "phase3-pw-changed@example.edu",
                    old_password,
                )
            assert exc_info.value.code == "unauthenticated"
            assert exc_info.value.message == "That email and password do not match."

        with session_factory() as check_session:
            persisted = check_session.get(User, user_id)
            assert persisted is not None
            assert persisted.password_hash == concurrent_new_hash
            assert persisted.failed_logins == 5
            assert persisted.locked_until == locked_ts
            assert persisted.session_version == 4
            assert persisted.last_login_at is None
    finally:
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_login_phase3_deleted_user_mid_flight_raises_unauthenticated(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    password = "Correct-Horse-Battery-99!"

    with session_factory() as setup_session:
        user = User(
            email="phase3-deleted@example.edu",
            password_hash=hash_password(password),
            role="student",
            display_name="Deleted User",
        )
        setup_session.add(user)
        setup_session.commit()
        user_id = user.id

    orig_verify = auth_service.verify_and_update_password

    def _delete_during_argon2(pw: str, pw_hash: str) -> tuple[bool, str | None]:
        valid, _ = orig_verify(pw, pw_hash)
        assert valid is True
        with session_factory() as other_session:
            other_user = other_session.get(User, user_id)
            assert other_user is not None
            other_session.delete(other_user)
            other_session.commit()
        return True, None

    monkeypatch.setattr(auth_service, "verify_and_update_password", _delete_during_argon2)

    try:
        with session_factory() as login_session:
            with pytest.raises(AppError) as exc_info:
                auth_service.authenticate_login(
                    login_session,
                    "phase3-deleted@example.edu",
                    password,
                )
            assert exc_info.value.code == "unauthenticated"
            assert exc_info.value.message == "That email and password do not match."
    finally:
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def _sign_in_as(
    client: TestClient,
    db_session: Session,
    *,
    role: str = "lecturer",
    password: str = "Correct-Horse-Battery-99!",
    display_name: str = "Test User",
    failed_logins: int = 0,
    locked_until: datetime | None = None,
) -> tuple[User, dict[str, str]]:
    user = create_user(
        db_session,
        password=password,
        role=role,
        display_name=display_name,
        failed_logins=failed_logins,
        locked_until=locked_until,
    )
    headers = csrf_headers(client)
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": password},
        headers=headers,
    )
    assert login_resp.status_code == 200
    return user, headers


@pytest.mark.parametrize("role", ["lecturer", "tutor", "student"])
def test_patch_me_allows_every_role_and_merges_profile_and_prefs(
    client: TestClient,
    db_session: Session,
    role: str,
) -> None:
    user, headers = _sign_in_as(client, db_session, role=role, display_name="Initial Name")

    resp1 = client.patch(
        "/api/v1/me",
        json={
            "display_name": "  Dr Lan Nguyen  ",
            "notification_prefs": {"viva_submitted": False},
        },
        headers=headers,
    )
    assert resp1.status_code == 200
    assert resp1.json() == {
        "id": str(user.id),
        "email": user.email,
        "display_name": "Dr Lan Nguyen",
        "role": role,
        "notification_prefs": {
            "invite_accepted": True,
            "viva_submitted": False,
        },
    }

    resp2 = client.patch(
        "/api/v1/me",
        json={"notification_prefs": {"invite_accepted": False}},
        headers=headers,
    )
    assert resp2.status_code == 200
    assert resp2.json()["notification_prefs"] == {
        "invite_accepted": False,
        "viva_submitted": False,
    }

    db_session.refresh(user)
    assert user.display_name == "Dr Lan Nguyen"
    assert user.notification_prefs == {
        "invite_accepted": False,
        "viva_submitted": False,
    }


def test_patch_me_empty_body_returns_200_with_no_db_write(
    client: TestClient,
    db_session: Session,
) -> None:
    user, headers = _sign_in_as(client, db_session, display_name="Unchanged Name")
    orig_updated_at = user.updated_at

    executed_writes: list[str] = []

    def _record_writes(
        _conn: object,
        _cursor: object,
        statement: str,
        _parameters: object,
        _context: object,
        _executemany: bool,
    ) -> None:
        normalized = statement.lstrip().upper()
        if normalized.startswith(("UPDATE ", "INSERT ", "DELETE ")):
            executed_writes.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", _record_writes)
    try:
        for body in ({}, {"notification_prefs": {}}):
            resp = client.patch("/api/v1/me", json=body, headers=headers)
            assert resp.status_code == 200
            assert resp.json()["display_name"] == "Unchanged Name"
    finally:
        event.remove(bind, "before_cursor_execute", _record_writes)

    assert executed_writes == []
    db_session.refresh(user)
    assert user.updated_at == orig_updated_at


def test_patch_me_rejects_unknown_fields_and_invalid_inputs(
    client: TestClient,
    db_session: Session,
) -> None:
    current_pw = "Correct-Horse-Battery-99!"
    _, headers = _sign_in_as(client, db_session, password=current_pw)
    common_pw = next(iter(get_common_passwords()))

    bad_payloads: list[tuple[dict[str, object], str]] = [
        ({"role": "lecturer"}, "role"),
        ({"notification_prefs": {"unknown_key": True}}, "notification_prefs.unknown_key"),
        ({"display_name": None}, "display_name"),
        ({"notification_prefs": None}, "notification_prefs"),
        ({"notification_prefs": {"viva_submitted": None}}, "notification_prefs.viva_submitted"),
        ({"notification_prefs": {"viva_submitted": "true"}}, "notification_prefs.viva_submitted"),
        ({"display_name": "   "}, "display_name"),
        ({"display_name": "A" * 101}, "display_name"),
        ({"new_password": "Another-Strong-Password-1!"}, "current_password"),
        ({"current_password": current_pw}, "new_password"),
        ({"current_password": current_pw, "new_password": "short"}, "new_password"),
        ({"current_password": current_pw, "new_password": common_pw}, "new_password"),
        ({"current_password": current_pw, "new_password": current_pw}, "new_password"),
    ]

    for payload, expected_field in bad_payloads:
        resp = client.patch("/api/v1/me", json=payload, headers=headers)
        assert resp.status_code == 422, f"Expected 422 for {payload!r}, got {resp.status_code}"
        body = resp.json()
        assert body["error"]["code"] == "validation_error"
        assert expected_field in body["error"]["fields"], (
            f"Expected {expected_field!r} in {body['error']['fields']!r}"
        )


def test_patch_me_while_locked_allows_profile_and_prefs_but_blocks_password_change(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Relative to now: the session JWT expiry is checked against the real clock.
    fixed_now = datetime.now(UTC).replace(microsecond=0)
    monkeypatch.setattr(auth_service, "_utc_now", lambda: fixed_now)

    user, headers = _sign_in_as(client, db_session, display_name="Before Lock")
    locked_until = fixed_now + timedelta(seconds=45)
    user.failed_logins = 5
    user.locked_until = locked_until
    db_session.commit()

    name_resp = client.patch(
        "/api/v1/me",
        json={"display_name": "During Lock Name"},
        headers=headers,
    )
    assert name_resp.status_code == 200
    assert name_resp.json()["display_name"] == "During Lock Name"

    prefs_resp = client.patch(
        "/api/v1/me",
        json={"notification_prefs": {"viva_submitted": False}},
        headers=headers,
    )
    assert prefs_resp.status_code == 200
    assert prefs_resp.json()["notification_prefs"]["viva_submitted"] is False

    db_session.refresh(user)
    assert user.failed_logins == 5
    assert user.locked_until == locked_until

    pw_resp = client.patch(
        "/api/v1/me",
        json={
            "current_password": "Correct-Horse-Battery-99!",
            "new_password": "New-Strong-Password-2026!",
        },
        headers=headers,
    )
    assert pw_resp.status_code == 429
    assert pw_resp.json()["error"]["code"] == "rate_limited"
    assert pw_resp.headers.get("Retry-After") == "45"


def test_patch_me_password_change_emits_single_cookie_revokes_old_and_resets_lock_state(
    client: TestClient,
    db_session: Session,
) -> None:
    old_pw = "Correct-Horse-Battery-99!"
    new_pw = "Brand-New-Strong-Password-88!"
    user, headers = _sign_in_as(client, db_session, password=old_pw)

    old_session_token = client.cookies.get(auth_service.SESSION_COOKIE_NAME)
    assert old_session_token is not None
    old_sv = _decode_jwt_payload(old_session_token)["sv"]
    assert isinstance(old_sv, int)

    # Simulate prior failed attempts before a successful password change.
    user.failed_logins = 3
    db_session.commit()

    resp = client.patch(
        "/api/v1/me",
        json={"current_password": old_pw, "new_password": new_pw},
        headers=headers,
    )
    assert resp.status_code == 200

    session_set_cookies = _get_set_cookies(resp.headers, auth_service.SESSION_COOKIE_NAME)
    assert len(session_set_cookies) == 1
    assert _get_set_cookies(resp.headers, auth_service.CSRF_COOKIE_NAME) == []

    new_session_token = client.cookies.get(auth_service.SESSION_COOKIE_NAME)
    assert new_session_token is not None
    assert new_session_token != old_session_token
    new_claims = _decode_jwt_payload(new_session_token)
    assert new_claims["sv"] == old_sv + 1

    db_session.refresh(user)
    assert user.session_version == old_sv + 1
    assert user.failed_logins == 0
    assert user.locked_until is None

    # New session works on GET /me.
    assert client.get("/api/v1/me").status_code == 200

    # Old session JWT is rejected.
    client.cookies.clear()
    client.cookies.set(auth_service.SESSION_COOKIE_NAME, old_session_token)
    assert client.get("/api/v1/me").status_code == 401

    # Fresh unauthenticated GET without csrf_token still gets csrf_token from middleware.
    client.cookies.clear()
    fresh_get = client.get("/api/v1/health")
    assert len(_get_set_cookies(fresh_get.headers, auth_service.CSRF_COOKIE_NAME)) == 1

    # Old password cannot sign in; new password can.
    fresh_headers = csrf_headers(client)
    old_login = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": old_pw},
        headers=fresh_headers,
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": new_pw},
        headers=fresh_headers,
    )
    assert new_login.status_code == 200


def test_patch_me_wrong_current_password_shares_lockout_with_login(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Relative to now: the session JWT expiry is checked against the real clock.
    fixed_now = datetime.now(UTC).replace(microsecond=0)
    monkeypatch.setattr(auth_service, "_utc_now", lambda: fixed_now)

    real_pw = "Correct-Horse-Battery-99!"
    user, headers = _sign_in_as(client, db_session, password=real_pw)
    saved_session = client.cookies.get(auth_service.SESSION_COOKIE_NAME)
    assert saved_session is not None

    # Burn 3 attempts via POST /auth/login on a separate cookie jar / login call,
    # then restore the signed-in session cookie for PATCH /me.
    for _ in range(3):
        bad_login = client.post(
            "/api/v1/auth/login",
            json={"email": user.email, "password": "wrong-login-password"},
            headers=headers,
        )
        assert bad_login.status_code == 401

    client.cookies.set(auth_service.SESSION_COOKIE_NAME, saved_session)
    db_session.refresh(user)
    assert user.failed_logins == 3

    # 4th failure via PATCH /me -> 422 with fields.current_password and 1 try left.
    fourth = client.patch(
        "/api/v1/me",
        json={
            "current_password": "wrong-current-password",
            "new_password": "New-Strong-Password-2026!",
        },
        headers=headers,
    )
    assert fourth.status_code == 422
    fourth_body = fourth.json()
    assert fourth_body["error"]["code"] == "validation_error"
    assert "1 try left" in fourth_body["error"]["fields"]["current_password"]

    # 5th failure via PATCH /me -> 429 rate_limited with Retry-After: 60.
    fifth = client.patch(
        "/api/v1/me",
        json={
            "current_password": "wrong-current-password",
            "new_password": "New-Strong-Password-2026!",
        },
        headers=headers,
    )
    assert fifth.status_code == 429
    assert fifth.json()["error"]["code"] == "rate_limited"
    assert fifth.headers.get("Retry-After") == "60"

    # Subsequent POST /auth/login is immediately locked too.
    blocked_login = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": real_pw},
        headers=headers,
    )
    assert blocked_login.status_code == 429
    assert blocked_login.headers.get("Retry-After") == "60"


def test_patch_me_requires_csrf_and_origin(
    client: TestClient,
    db_session: Session,
) -> None:
    _, headers = _sign_in_as(client, db_session)

    missing_origin = client.patch(
        "/api/v1/me",
        json={"display_name": "No Origin"},
        headers={"X-CSRF-Token": headers["X-CSRF-Token"]},
    )
    assert missing_origin.status_code == 403
    assert missing_origin.json()["error"]["code"] == "csrf_failed"

    bad_csrf = client.patch(
        "/api/v1/me",
        json={"display_name": "Bad CSRF"},
        headers={"Origin": "http://localhost:3000", "X-CSRF-Token": "wrong-token"},
    )
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["error"]["code"] == "csrf_failed"
