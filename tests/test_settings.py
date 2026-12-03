import pytest
from pydantic import ValidationError

from api.settings import Settings


def test_settings_load_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db:5432/x")
    monkeypatch.setenv("JWT_SECRET", "s3cret")
    settings = Settings()  # type: ignore[call-arg]  # values come from env
    assert settings.database_url == "postgresql+psycopg://u:p@db:5432/x"
    assert settings.jwt_secret.get_secret_value() == "s3cret"


def test_missing_jwt_secret_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db:5432/x")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]
