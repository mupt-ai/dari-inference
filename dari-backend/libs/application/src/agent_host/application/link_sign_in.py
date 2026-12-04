"""Sign-in tickets for the Dari Link pages."""

from __future__ import annotations

from datetime import UTC, datetime
import json

from .credentials import CredentialCipher


class LinkSignInTickets:
    """Seal the note that signs the Link pages in as a Dari user."""

    def __init__(self, *, cipher: CredentialCipher) -> None:
        self._cipher = cipher

    async def ticket(self, *, user_id: str, state: str) -> str:
        """A sealed note that this user signed in to Dari Link for ``state``."""
        return await self._cipher.encrypt(
            json.dumps(
                {
                    "version": 1,
                    "sign_in": True,
                    "user_id": user_id,
                    "state": state,
                    "issued_at": round(datetime.now(tz=UTC).timestamp() * 1000),
                },
                separators=(",", ":"),
                sort_keys=True,
            )
        )
