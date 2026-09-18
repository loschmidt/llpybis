"""The openBIS client: session handling plus the generated V3 API."""

from __future__ import annotations

import logging
from typing import Any

from ._generated.facade import GeneratedApplicationServerApi, GeneratedDataStoreServerApi
from .errors import NotLoggedIn, TransactionError
from .transaction import APPLICATION_SERVER_PARTICIPANT, AFS_SERVER_PARTICIPANT, Transaction
from .transport import AS_PATH, DSS_PATH, Transport

logger = logging.getLogger(__name__)


class _ApiBase:
    """Routes a generated facade call either straight out or through an open transaction."""

    _PARTICIPANT = APPLICATION_SERVER_PARTICIPANT

    def __init__(self, client: "Openbis", path: str) -> None:
        self._client = client
        self._path = path

    def _session_token(self) -> str:
        return self._client.require_token()

    def _call(self, method: str, params: list[Any], return_type: str | None) -> Any:
        transaction = self._client.current_transaction
        if transaction is not None:
            return transaction.execute_operation(self._PARTICIPANT, method, params)
        return self._client.transport.call(self._path, method, params)


class ApplicationServerApi(_ApiBase, GeneratedApplicationServerApi):
    """The 157 generated AS methods, mirroring ``IApplicationServerApi``."""

    _PARTICIPANT = APPLICATION_SERVER_PARTICIPANT


class DataStoreServerApi(_ApiBase, GeneratedDataStoreServerApi):
    """The generated DSS methods."""

    _PARTICIPANT = AFS_SERVER_PARTICIPANT


class Openbis:
    """Connection to an openBIS server.

    Exposes the generated V3 API as :attr:`v3`. The pybis-compatible surface is added by
    :mod:`llpybis.compat`, which subclasses this.
    """

    def __init__(
        self,
        url: str,
        verify_certificates: bool = True,
        timeout: float | None = None,
        token: str | None = None,
        dss_url: str | None = None,
    ) -> None:
        self.transport = Transport(url, verify_certificates=verify_certificates, timeout=timeout)
        self.token: str | None = token
        self._interactive_session_key: str | None = None
        self._transaction: Transaction | None = None

        self.v3 = ApplicationServerApi(self, AS_PATH)
        self._dss_transport = (
            Transport(dss_url, verify_certificates=verify_certificates, timeout=timeout)
            if dss_url
            else None
        )
        self.dss = DataStoreServerApi(self, DSS_PATH)

    # -- session ---------------------------------------------------------------

    def login(self, username: str, password: str) -> str:
        token = self.transport.call(AS_PATH, "login", [username, password], as_objects=False)
        if not token:
            raise NotLoggedIn(f"Login failed for user '{username}'.")
        self.token = str(token)
        return self.token

    def login_as(self, username: str, password: str, as_user: str) -> str:
        token = self.transport.call(
            AS_PATH, "loginAs", [username, password, as_user], as_objects=False
        )
        if not token:
            raise NotLoggedIn(f"Login as '{as_user}' failed.")
        self.token = str(token)
        return self.token

    def logout(self) -> None:
        if self.token is None:
            return
        self.transport.call(AS_PATH, "logout", [self.token], as_objects=False)
        self.token = None

    def is_session_active(self) -> bool:
        if self.token is None:
            return False
        return bool(
            self.transport.call(AS_PATH, "isSessionActive", [self.token], as_objects=False)
        )

    def require_token(self) -> str:
        if not self.token:
            raise NotLoggedIn("Not logged in - call login() first.")
        return self.token

    # -- transactions ----------------------------------------------------------

    def set_interactive_session_key(self, key: str) -> None:
        """Set the key matching the server's ``api.v3.transaction.interactive-session-key``."""
        self._interactive_session_key = key

    @property
    def current_transaction(self) -> Transaction | None:
        return self._transaction

    def transaction(self, interactive_session_key: str | None = None) -> Transaction:
        """Begin a two-phase-commit transaction.

        Use as a context manager; it commits on a clean exit and rolls back on an exception.
        """
        if self._transaction is not None:
            raise TransactionError(
                f"A transaction is already open ({self._transaction.transaction_id})."
            )
        key = interactive_session_key or self._interactive_session_key
        if not key:
            raise TransactionError(
                "No interactive session key set. Call set_interactive_session_key() with the "
                "value of api.v3.transaction.interactive-session-key from the server's "
                "service.properties."
            )
        self.require_token()
        transaction = Transaction(self, key).begin()
        self._transaction = transaction
        return transaction

    def _clear_transaction(self, transaction: Transaction) -> None:
        if self._transaction is transaction:
            self._transaction = None

    # -- misc ------------------------------------------------------------------

    def get_server_information(self) -> Any:
        return self.transport.call(
            AS_PATH, "getServerInformation", [self.require_token()], as_objects=False
        )

    def __repr__(self) -> str:
        state = "connected" if self.token else "not logged in"
        return f"Openbis({self.transport.base_url!r}, {state})"
