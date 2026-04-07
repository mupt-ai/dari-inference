from __future__ import annotations

from http import HTTPStatus

from app.health import HealthState


def test_health_state_defaults_to_live_but_not_ready() -> None:
    state = HealthState()

    assert state.response_for_path("/livez") == (HTTPStatus.OK, b"ok")
    assert state.response_for_path("/readyz") == (
        HTTPStatus.SERVICE_UNAVAILABLE,
        b"not_ready",
    )


def test_health_state_reports_ready_after_transition() -> None:
    state = HealthState()

    state.mark_ready()

    assert state.response_for_path("/readyz") == (HTTPStatus.OK, b"ok")


def test_health_state_reports_not_found_for_unknown_path() -> None:
    state = HealthState()

    assert state.response_for_path("/healthz") == (
        HTTPStatus.NOT_FOUND,
        b"not_found",
    )
