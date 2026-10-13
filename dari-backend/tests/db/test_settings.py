from sqlalchemy.engine import make_url

import pytest

from agent_host.db import DbSettings


@pytest.mark.parametrize(
    "name,value",
    [
        ("DATABASE_POOL_SIZE", "0"),
        ("DATABASE_POOL_SIZE", "-1"),
        ("DATABASE_POOL_SIZE", "1.5"),
        ("DATABASE_MAX_OVERFLOW", "-1"),
        ("DATABASE_POOL_TIMEOUT", "0"),
        ("DATABASE_POOL_TIMEOUT", "4"),
        ("DATABASE_POOL_TIMEOUT", "nan"),
        ("DATABASE_POOL_TIMEOUT", "inf"),
    ],
)
def test_pool_settings_reject_unbounded_or_invalid_values(
    name: str, value: str
) -> None:
    with pytest.raises(ValueError):
        DbSettings.from_env({name: value})


def test_database_url_override_builds_driver_specific_urls() -> None:
    settings = DbSettings.from_env(
        {
            "DATABASE_URL": "postgresql://agent:secret@example.internal:5432/agent_host",
        }
    )

    async_url = make_url(settings.async_url)
    alembic_url = make_url(settings.alembic_url)

    assert async_url.drivername == "postgresql+asyncpg"
    assert alembic_url.drivername == "postgresql+psycopg"
    assert async_url.username == "agent"
    assert async_url.password == "secret"
    assert async_url.host == "example.internal"
    assert async_url.port == 5432
    assert async_url.database == "agent_host"


def test_component_variables_build_urls_when_override_is_missing() -> None:
    settings = DbSettings.from_env(
        {
            "DATABASE_HOST": "db.internal",
            "DATABASE_NAME": "agent_host",
            "DATABASE_USER": "agent_host_app",
            "DATABASE_PASSWORD": "topsecret",
        }
    )

    async_url = make_url(settings.async_url)
    alembic_url = make_url(settings.alembic_url)

    assert async_url.drivername == "postgresql+asyncpg"
    assert alembic_url.drivername == "postgresql+psycopg"
    assert async_url.username == "agent_host_app"
    assert async_url.password == "topsecret"
    assert async_url.host == "db.internal"
    assert async_url.port == 5432
    assert async_url.database == "agent_host"


def test_missing_component_variables_raise_clear_error() -> None:
    settings = DbSettings.from_env({"DATABASE_HOST": "db.internal"})

    with pytest.raises(ValueError, match="DATABASE_URL"):
        _ = settings.async_url


def test_invalid_database_port_raises_clear_error() -> None:
    with pytest.raises(ValueError, match="DATABASE_PORT"):
        DbSettings.from_env({"DATABASE_PORT": "not-a-port"})
