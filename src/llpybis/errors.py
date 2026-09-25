"""Exceptions raised by llpybis."""

from __future__ import annotations


class LLPybisError(ValueError):
    """Base class for every error raised by this client.

    Derives from ``ValueError`` because pybis raises bare ``ValueError`` for every failure, and
    existing code catches that. Inheriting keeps ``except ValueError`` working for a drop-in
    caller while still allowing ``except LLPybisError`` for new code.
    """

class EntityNotFoundError(LLPybisError):
    """An error raised when a resource is not found."""

class ConnectionFailed(LLPybisError):
    """The openBIS server could not be reached."""


class ServerError(LLPybisError):
    """The server returned a JSON-RPC error.

    ``message`` is openBIS's own text; the original payload is kept on ``data`` because openBIS
    puts the Java stack trace there and it is often the only usable diagnostic.
    """

    def __init__(self, message: str, data: object = None) -> None:
        super().__init__(message)
        self.data = data


class NotLoggedIn(LLPybisError):
    """An API call needs a session token and none is set."""


class NotFetchedException(LLPybisError):
    """A field was read that the fetch options did not request.

    Mirrors the Java client. Returning ``None`` instead would make an unfetched field look
    identical to an empty one.
    """


class TransactionError(LLPybisError):
    """A two-phase-commit transaction could not be started, committed or rolled back."""
