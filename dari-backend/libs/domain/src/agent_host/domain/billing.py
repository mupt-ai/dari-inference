"""Billing vocabulary shared by the routing contracts, models, and fee calculator."""

from typing import Literal


RoutingBillingTerminalOutcome = Literal[
    "completed",
    "customer_canceled",
    "provider_failed",
    "selection",
]
# Decimal places every money column and every quantized amount carry. Ten is
# needed because per-token prices are around a ten-millionth of a dollar.
BILLING_MONEY_SCALE = 10

ROUTING_BILLING_TERMINAL_OUTCOME_VALUES: tuple[RoutingBillingTerminalOutcome, ...] = (
    "completed",
    "customer_canceled",
    "provider_failed",
    "selection",
)
