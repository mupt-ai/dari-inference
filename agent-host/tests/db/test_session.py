import pytest

from agent_host.db import DbSettings, build_async_engine, build_async_session_factory


def test_session_factory_requires_explicit_engine() -> None:
    with pytest.raises(TypeError, match="bind"):
        build_async_session_factory()  # type: ignore[call-arg]


def test_session_factory_uses_supplied_engine() -> None:
    engine = build_async_engine(
        DbSettings.from_env(
            {
                "DATABASE_HOST": "db.internal",
                "DATABASE_NAME": "agent_host",
                "DATABASE_USER": "agent_host_app",
                "DATABASE_PASSWORD": "topsecret",
            }
        )
    )

    session_factory = build_async_session_factory(engine)

    assert session_factory.kw["bind"] is engine
    assert session_factory.kw["expire_on_commit"] is False
