"""Error types with the exit code they map to.

Exit codes are documented in the README and are stable, so scripts can rely
on them:

    0   success
    2   wrong command line
    3   configuration or credential problem
    4   could not reach the model / model returned nothing
    130 interrupted by the user
"""

from __future__ import annotations


class AiqError(Exception):
    """Base class for every error aiq reports to the user.

    A hint is an optional extra line that tells the reader what to do next;
    it is printed as part of the message, so it must never contain secrets.
    """

    exit_code = 4
    hint: str | None = None

    def __init__(self, message: str = "", *, hint: str | None = None) -> None:
        super().__init__(message)
        if hint is not None:
            self.hint = hint

    @property
    def message(self) -> str:
        return str(self.args[0]) if self.args else ""

    def __str__(self) -> str:
        text = self.message
        if self.hint:
            return text + "\n  hint: " + self.hint
        return text


class UsageError(AiqError):
    exit_code = 2


class ConfigError(AiqError):
    """Configuration file is missing, malformed or contradicts itself."""

    exit_code = 3


class CredentialError(AiqError):
    """No API key could be found for the selected provider."""

    exit_code = 3


class ModelError(AiqError):
    """The endpoint is unreachable, or the model answered with nothing usable."""

    exit_code = 4

