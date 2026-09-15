"""API key authentication.

Keys are configured as ``label:secret`` pairs in ``API_KEYS``. The label becomes
the caller's identity and is written to ``user_id`` on every job and saved
configuration, so each key sees only its own work.

Two deliberate choices:

1.  **Comparison is constant-time.** A plain ``==`` on a secret leaks its prefix
    through response timing, which is enough to recover a key one byte at a
    time. :func:`hmac.compare_digest` takes the same time whatever the input.
2.  **Labels are not secrets.** They appear in logs and in ``user_id``; only the
    secret half of the pair is sensitive. Never log the secret.

When no keys are configured the API is open. That keeps local development and
the offline test suite working without ceremony -- but it is refused outright in
production, see :meth:`Settings.assert_auth_configured`.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass

from app.core.config import settings

# The header clients send their key in. Chosen over `Authorization: Bearer`
# because this is a shared service key, not a per-user bearer token, and the
# distinction keeps it from being mistaken for an OAuth flow.
API_KEY_HEADER = "X-API-Key"


@dataclass(frozen=True)
class Principal:
    """An authenticated caller."""

    label: str

    @property
    def id(self) -> str:
        return self.label


# The identity used when authentication is disabled. It is a real, stable value
# rather than None so ownership filtering behaves identically either way: with
# auth off, everything is owned by "anonymous" and therefore all visible.
ANONYMOUS = Principal(label="anonymous")


def parse_api_keys(entries: list[str]) -> dict[str, str]:
    """Build a ``{secret: label}`` mapping from ``label:secret`` strings.

    An entry with no colon is treated as a bare secret and labelled by its own
    first eight characters, so a quick single-key setup still yields a stable,
    non-secret identity.
    """
    mapping: dict[str, str] = {}
    for entry in entries:
        entry = entry.strip()
        if not entry:
            continue
        label, separator, secret = entry.partition(":")
        if not separator:
            secret = entry
            label = f"key-{entry[:8]}"
        label, secret = label.strip(), secret.strip()
        if secret:
            mapping[secret] = label or f"key-{secret[:8]}"
    return mapping


def authenticate(presented: str | None) -> Principal:
    """Resolve an API key to a :class:`Principal`.

    Raises :class:`~app.core.errors.AuthenticationError` if the key is missing
    or unknown. Returns :data:`ANONYMOUS` when authentication is disabled.
    """
    from app.core.errors import AuthenticationError

    known = settings.api_key_map
    if not known:
        return ANONYMOUS

    if not presented:
        raise AuthenticationError(detail="no API key presented")

    # Every configured key is compared even after a match, so the time taken
    # does not reveal which key matched or how many are configured.
    matched: str | None = None
    for secret, label in known.items():
        if hmac.compare_digest(presented, secret):
            matched = label

    if matched is None:
        raise AuthenticationError(detail="unrecognised API key")

    return Principal(label=matched)
