"""Connection settings the hosted database depends on (D-062)."""

from typing import Any

import psycopg
import pytest

from jobradar.db import connect


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def fake_connect(url: str, **kwargs: Any) -> None:
        captured.update(url=url, **kwargs)

    monkeypatch.setattr(psycopg, "connect", fake_connect)
    return captured


def test_connect_never_prepares_statements(
    seen: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Supabase's transaction pooler may run each transaction on a different server
    # connection, where a statement prepared earlier doesn't exist.
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    connect(autocommit=True)
    assert seen["prepare_threshold"] is None
    assert seen["autocommit"] is True
