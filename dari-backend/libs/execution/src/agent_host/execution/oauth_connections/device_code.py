"""RFC 8628 device sign-in helpers shared by OAuth connections."""

from datetime import UTC, datetime, timedelta
from typing import Any

from .tokens import positive_int


DEVICE_CODE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
# Device codes commonly live 15 minutes when the provider does not say.
DEFAULT_DEVICE_CODE_LIFETIME = 15 * 60


def device_code_expires_at(device: dict[str, Any]) -> datetime:
    """When the provider stops accepting the device code."""
    return datetime.now(tz=UTC) + timedelta(
        seconds=positive_int(
            device.get("expires_in"), default=DEFAULT_DEVICE_CODE_LIFETIME
        )
    )


def raise_for_device_approval(error_code: object, *, provider: str) -> None:
    """Word a device token error the user can act on; other errors pass."""
    if error_code in ("authorization_pending", "slow_down"):
        raise ValueError(
            f"{provider} approval is still pending. Enter the code at {provider}, "
            "finish approval, then try again."
        )
    if error_code in ("access_denied", "authorization_denied"):
        raise ValueError(
            f"The sign-in was declined on {provider}. Start again to retry."
        )
    if error_code == "expired_token":
        raise ValueError(f"The {provider} sign-in code expired. Start again.")
