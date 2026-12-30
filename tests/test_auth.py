from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import jwt
import pytest
from fastapi import HTTPException

from src.auth import (
    CurrentUser,
    JWT_ALGORITHM,
    JWT_SECRET_KEY,
    create_access_token,
    get_current_user,
    hash_password,
    require_roles,
    verify_password,
)


def make_user():
    return {
        "user_id": "test-user-001",
        "email": "test@example.com",
        "full_name": "Test User",
        "role": "analyst",
        "is_active": True,
    }


def test_password_hashing():
    password = "TestPassword123"

    hashed = hash_password(password)

    assert hashed != password
    assert verify_password(password, hashed)
    assert not verify_password("WrongPassword123", hashed)


def test_invalid_password_hash_returns_false():
    assert not verify_password("password", "invalid-hash")


def test_create_access_token():
    token = create_access_token(make_user())

    payload = jwt.decode(
        token,
        JWT_SECRET_KEY,
        algorithms=[JWT_ALGORITHM],
    )

    assert payload["sub"] == "test-user-001"
    assert payload["email"] == "test@example.com"
    assert payload["role"] == "analyst"


def test_get_current_user_from_valid_token():
    token = create_access_token(make_user())

    credentials = MagicMock()
    credentials.credentials = token

    user = get_current_user(credentials)

    assert user.user_id == "test-user-001"
    assert user.email == "test@example.com"
    assert user.role == "analyst"


def test_invalid_jwt_rejected():
    credentials = MagicMock()
    credentials.credentials = "invalid.token.value"

    with pytest.raises(HTTPException) as exc:
        get_current_user(credentials)

    assert exc.value.status_code == 401


def test_expired_jwt_rejected():
    now = datetime.now(timezone.utc)

    payload = {
        "sub": "test-user-001",
        "email": "test@example.com",
        "name": "Test User",
        "role": "analyst",
        "iat": int((now - timedelta(minutes=10)).timestamp()),
        "exp": int((now - timedelta(minutes=5)).timestamp()),
    }

    token = jwt.encode(
        payload,
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    credentials = MagicMock()
    credentials.credentials = token

    with pytest.raises(HTTPException) as exc:
        get_current_user(credentials)

    assert exc.value.status_code == 401
    assert exc.value.detail == "Token has expired."


def test_jwt_without_subject_rejected():
    token = jwt.encode(
        {
            "email": "test@example.com",
            "name": "Test User",
            "role": "analyst",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        },
        JWT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    credentials = MagicMock()
    credentials.credentials = token

    with pytest.raises(HTTPException) as exc:
        get_current_user(credentials)

    assert exc.value.status_code == 401
    assert exc.value.detail == "Token missing subject."


def test_role_authorization_allows_analyst():
    user = CurrentUser(
        user_id="test-user-001",
        email="test@example.com",
        full_name="Test User",
        role="analyst",
    )

    checker = require_roles("analyst", "admin")

    assert checker(user) == user


def test_role_authorization_rejects_unauthorized_user():
    user = CurrentUser(
        user_id="test-user-001",
        email="test@example.com",
        full_name="Test User",
        role="viewer",
    )

    checker = require_roles("analyst", "admin")

    with pytest.raises(HTTPException) as exc:
        checker(user)

    assert exc.value.status_code == 403
