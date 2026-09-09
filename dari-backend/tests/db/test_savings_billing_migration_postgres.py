from __future__ import annotations

from collections.abc import Iterator
import os
from pathlib import Path
import subprocess
import sys
import uuid

from agent_host.db import metadata as application_metadata
import pytest
from sqlalchemy import Engine, URL, create_engine, inspect, text
from sqlalchemy.engine import Inspector, make_url
from sqlalchemy.exc import OperationalError

from postgres_test_support import postgres_test_url


REPO_ROOT = Path(__file__).resolve().parents[2]
PREDECESSOR_REVISION = "d97dddcde8de"
SAVINGS_BILLING_REVISION = "218d81a319ba"
PRUNE_REVISION = "d03b98c5674d"
HEAD_REVISION = "049441f79155"
NEW_TABLES = {
    "billing_funding_receipts",
    "billing_purchase_operations",
    "metronome_webhook_receipts",
    "organization_billing_state",
    "routing_billing_events",
    "routing_request_leases",
}
# The prune revision drops the Metronome webhook table again.
HEAD_TABLES = NEW_TABLES - {"metronome_webhook_receipts"}
ROUTING_REQUEST_BILLING_COLUMNS = {
    "admitted_at",
    "billing_policy_version",
    "billing_provider_attempts",
    "billing_reconciliation_attempted_at",
    "billing_terminal_outcome",
}
ROUTING_REQUEST_BILLING_CHECKS = {
    "ck_routing_requests_billing_admission_stamp_coherent",
    "ck_routing_requests_billing_policy_version_valid",
    "ck_routing_requests_billing_reconciliation_attempt_coherent",
    "ck_routing_requests_billing_terminal_outcome_valid",
}
LEGACY_TABLES = {
    "cost_events",
    "organization_billing_subscriptions",
    "organization_credit_grants",
}


def _run_alembic(database_url: URL, *arguments: str) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "libs/db/alembic.ini",
            *arguments,
        ],
        capture_output=True,
        cwd=REPO_ROOT,
        env=os.environ
        | {"DATABASE_URL": database_url.render_as_string(hide_password=False)},
        text=True,
    )
    if result.returncode != 0:
        pytest.fail(
            f"Alembic {' '.join(arguments)} failed:\n{result.stdout}\n{result.stderr}"
        )


def _drop_database(admin_engine: Engine, database_name: str) -> None:
    with admin_engine.connect() as connection:
        connection.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = :database_name AND pid <> pg_backend_pid()"
            ),
            {"database_name": database_name},
        )
        connection.exec_driver_sql(
            f'DROP DATABASE IF EXISTS "{database_name}" WITH (FORCE)'
        )


@pytest.fixture
def billing_migration_database() -> Iterator[URL]:
    configured_url = postgres_test_url()
    if configured_url is None:
        pytest.skip("PostgreSQL is required for executable migration coverage")
    database_url = make_url(configured_url).set(drivername="postgresql+psycopg")
    admin_url = database_url.set(database="postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    database_name = f"agent_host_billing_migration_{uuid.uuid4().hex}"
    created = False
    try:
        try:
            with admin_engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except OperationalError:
            pytest.skip("PostgreSQL is unavailable for executable migration coverage")
        with admin_engine.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{database_name}"')
        created = True
        yield database_url.set(database=database_name)
    finally:
        if created:
            _drop_database(admin_engine, database_name)
        admin_engine.dispose()


def _constraint_names(table_name: str) -> set[str]:
    table = application_metadata.tables[table_name]
    return {
        constraint.name
        for constraint in table.constraints
        if constraint.name is not None and constraint is not table.primary_key
    }


def _installed_constraint_names(
    database_inspector: Inspector,
    table_name: str,
) -> set[str]:
    names = {
        constraint["name"]
        for constraint in database_inspector.get_check_constraints(table_name)
    }
    names.update(
        constraint["name"]
        for constraint in database_inspector.get_unique_constraints(table_name)
        if constraint["name"] is not None
    )
    names.update(
        constraint["name"]
        for constraint in database_inspector.get_foreign_keys(table_name)
        if constraint["name"] is not None
    )
    return names


def _assert_head_schema(engine: Engine, predecessor_tables: set[str]) -> None:
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            HEAD_REVISION
        )
        database_inspector = inspect(connection)
        head_tables = set(database_inspector.get_table_names())
        assert head_tables - predecessor_tables == HEAD_TABLES
        assert LEGACY_TABLES <= head_tables

        for table_name in HEAD_TABLES:
            installed_columns = {
                column["name"] for column in database_inspector.get_columns(table_name)
            }
            assert installed_columns == set(
                application_metadata.tables[table_name].columns.keys()
            )
            assert {
                index["name"]
                for index in database_inspector.get_indexes(table_name)
                if index.get("duplicates_constraint") is None
            } == {
                index.name for index in application_metadata.tables[table_name].indexes
            }
            assert _installed_constraint_names(database_inspector, table_name) == (
                _constraint_names(table_name)
            )
            assert set(
                database_inspector.get_pk_constraint(table_name)["constrained_columns"]
            ) == {
                column.name
                for column in application_metadata.tables[table_name].primary_key
            }

        routing_request_columns = {
            column["name"]
            for column in database_inspector.get_columns("routing_requests")
        }
        assert ROUTING_REQUEST_BILLING_COLUMNS <= routing_request_columns
        routing_request_checks = {
            constraint["name"]
            for constraint in database_inspector.get_check_constraints(
                "routing_requests"
            )
        }
        assert ROUTING_REQUEST_BILLING_CHECKS <= routing_request_checks


def test_savings_billing_migration_round_trips_and_matches_metadata(
    billing_migration_database: URL,
) -> None:
    _run_alembic(
        billing_migration_database,
        "upgrade",
        PREDECESSOR_REVISION,
    )
    engine = create_engine(billing_migration_database)
    try:
        predecessor_tables = set(inspect(engine).get_table_names())
        assert LEGACY_TABLES <= predecessor_tables
        assert not NEW_TABLES & predecessor_tables

        _run_alembic(
            billing_migration_database,
            "upgrade",
            SAVINGS_BILLING_REVISION,
        )
        ledger_inspector = inspect(engine)
        assert set(ledger_inspector.get_table_names()) - predecessor_tables == (
            NEW_TABLES
        )
        assert "setup_status" in {
            column["name"]
            for column in ledger_inspector.get_columns("organization_billing_state")
        }

        _run_alembic(billing_migration_database, "upgrade", PRUNE_REVISION)
        assert "balance_usd" in {
            column["name"]
            for column in inspect(engine).get_columns("organization_billing_state")
        }
        _run_alembic(billing_migration_database, "upgrade", "head")
        _assert_head_schema(engine, predecessor_tables)
        _run_alembic(billing_migration_database, "check")
        diagnostics_views = set(inspect(engine).get_view_names(schema="diagnostics"))
        assert {
            "routing_billing_events",
            "organization_billing_state",
            "routing_request_leases",
        } <= diagnostics_views
        assert ROUTING_REQUEST_BILLING_COLUMNS <= {
            column["name"]
            for column in inspect(engine).get_columns(
                "routing_requests", schema="diagnostics"
            )
        }

        _run_alembic(
            billing_migration_database,
            "downgrade",
            SAVINGS_BILLING_REVISION,
        )
        restored_inspector = inspect(engine)
        assert set(restored_inspector.get_table_names()) - predecessor_tables == (
            NEW_TABLES
        )
        assert {"setup_status", "projected_spendable_balance_usd"} <= {
            column["name"]
            for column in restored_inspector.get_columns("organization_billing_state")
        }

        _run_alembic(
            billing_migration_database,
            "downgrade",
            PREDECESSOR_REVISION,
        )
        downgraded_inspector = inspect(engine)
        assert set(downgraded_inspector.get_table_names()) == predecessor_tables
        assert not ROUTING_REQUEST_BILLING_COLUMNS & {
            column["name"]
            for column in downgraded_inspector.get_columns("routing_requests")
        }

        _run_alembic(billing_migration_database, "upgrade", "head")
        _assert_head_schema(engine, predecessor_tables)
        _run_alembic(billing_migration_database, "check")
    finally:
        engine.dispose()
