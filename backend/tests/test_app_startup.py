import pytest
from fastapi.testclient import TestClient

from app import create_app


@pytest.mark.parametrize("value", [None, ""])
def test_startup_requires_auth_secret_key(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("AUTH_SECRET_KEY", raising=False)
    else:
        monkeypatch.setenv("AUTH_SECRET_KEY", value)

    with (
        pytest.raises(ValueError, match="AUTH_SECRET_KEY"),
        TestClient(create_app()),
    ):
        pass
