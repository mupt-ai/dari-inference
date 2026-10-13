from agent_host.db import DbSettings, build_async_engine, build_async_session_factory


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
    assert engine.pool.size() == 10
    assert engine.pool._max_overflow == 0
    assert engine.pool.timeout() == 1


def test_engine_uses_configured_bounded_pool() -> None:
    engine = build_async_engine(
        DbSettings.from_env(
            {
                "DATABASE_URL": "postgresql://user:password@db/test",
                "DATABASE_POOL_SIZE": "3",
                "DATABASE_MAX_OVERFLOW": "2",
                "DATABASE_POOL_TIMEOUT": "0.5",
            }
        )
    )
    assert engine.pool.size() == 3
    assert engine.pool._max_overflow == 2
    assert engine.pool.timeout() == 0.5
