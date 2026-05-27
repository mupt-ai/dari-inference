"""Modal token credential parsing."""

from __future__ import annotations

from dataclasses import dataclass
import json


MODAL_TOKEN_CREDENTIAL_NAME = "MODAL_TOKEN"


@dataclass(frozen=True, slots=True)
class ModalTokenCredentials:
    """Modal API token pair used to authenticate SDK clients."""

    token_id: str
    token_secret: str


def parse_modal_token_credentials(value: str) -> ModalTokenCredentials:
    """Parse a Modal token pair from one stored credential value.

    Accepted values are either ``<token_id>:<token_secret>``, JSON with
    ``token_id``/``token_secret`` keys, or newline-delimited ``key=value`` pairs.
    """
    text = value.strip()
    if not text:
        raise ValueError("Modal credential value must not be empty.")

    parsed_json = _try_parse_json_token(text)
    if parsed_json is not None:
        return parsed_json

    parsed_key_values = _try_parse_key_value_token(text)
    if parsed_key_values is not None:
        return parsed_key_values

    token_id, separator, token_secret = text.partition(":")
    if separator == ":" and token_id.strip() and token_secret.strip():
        return ModalTokenCredentials(
            token_id=token_id.strip(),
            token_secret=token_secret.strip(),
        )

    raise ValueError(
        "Modal credential value must be '<token_id>:<token_secret>', JSON with "
        "token_id/token_secret, or newline-delimited token_id/token_secret entries."
    )


def _try_parse_json_token(text: str) -> ModalTokenCredentials | None:
    if not text.startswith("{"):
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("Modal credential JSON was invalid.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Modal credential JSON must be an object.")
    token_id = payload.get("token_id")
    token_secret = payload.get("token_secret")
    return _token_from_parts(token_id, token_secret)


def _try_parse_key_value_token(text: str) -> ModalTokenCredentials | None:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        key, separator, value = line.partition("=")
        if separator != "=":
            return None
        values[key.strip()] = value.strip().strip('"')
    if not values:
        return None
    return _token_from_parts(values.get("token_id"), values.get("token_secret"))


def _token_from_parts(token_id: object, token_secret: object) -> ModalTokenCredentials:
    if not isinstance(token_id, str) or not token_id.strip():
        raise ValueError("Modal credential token_id must be a non-empty string.")
    if not isinstance(token_secret, str) or not token_secret.strip():
        raise ValueError("Modal credential token_secret must be a non-empty string.")
    return ModalTokenCredentials(
        token_id=token_id.strip(),
        token_secret=token_secret.strip(),
    )
