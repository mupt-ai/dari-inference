"""Contracts for routing billing admission."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_host.domain import (
    ROUTING_BILLING_ADMISSION_ACTION_BY_CODE,
    RoutingBillingAdmissionAction,
    RoutingBillingAdmissionDenialCode,
)


class RoutingBillingAdmissionDeniedBody(BaseModel):
    """Stable public reason and recovery action for one HTTP 402 denial."""

    model_config = ConfigDict(extra="forbid")

    code: RoutingBillingAdmissionDenialCode
    message: str = Field(min_length=1, max_length=500)
    action: RoutingBillingAdmissionAction
    retry_after_seconds: Annotated[int, Field(strict=True, ge=1, le=3600)] | None = None

    @model_validator(mode="after")
    def validate_recovery_action(self) -> RoutingBillingAdmissionDeniedBody:
        if self.action != ROUTING_BILLING_ADMISSION_ACTION_BY_CODE[self.code]:
            raise ValueError("Billing admission code and recovery action do not match.")
        return self
