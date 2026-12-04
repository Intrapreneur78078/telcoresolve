import pytest
from pydantic import ValidationError

from app.config import Settings

REQUIRED = {
    "GROQ_API_KEY": "gsk_test",
    "JINA_API_KEY": "jina_test",
    "DATABASE_URL": "postgresql://user:pw@host/db",
}


def test_loads_required_values_from_environment(monkeypatch):
    for key, value in REQUIRED.items():
        monkeypatch.setenv(key, value)
    s = Settings(_env_file=None)  # ignore the real .env so the test is predictable
    assert s.groq_api_key.get_secret_value() == "gsk_test"
    assert s.auto_approve_limit_usd == 10.0


def test_secrets_are_hidden_when_printed(monkeypatch):
    for key, value in REQUIRED.items():
        monkeypatch.setenv(key, value)
    s = Settings(_env_file=None)
    assert "gsk_test" not in str(s)
    assert "gsk_test" not in repr(s.groq_api_key)


def test_missing_secret_fails_fast(monkeypatch):
    for key in REQUIRED:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValidationError) as err:
        Settings(_env_file=None)
    assert "groq_api_key" in str(err.value)


def test_invalid_number_is_rejected(monkeypatch):
    for key, value in REQUIRED.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AUTO_APPROVE_LIMIT_USD", "-5")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
