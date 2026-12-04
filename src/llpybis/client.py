"""The openBIS client: session handling plus the generated V3 API."""

from __future__ import annotations

import logging
from typing import Any

from ._generated.facade import GeneratedApplicationServerApi, GeneratedDataStoreServerApi
from .dto_base import DtoBase
from .errors import LLPybisError, NotLoggedIn, TransactionError
from .transaction import APPLICATION_SERVER_PARTICIPANT, Transaction
from .transport import AS_PATH, DSS_PATH, Transport
from .typeinfo import class_for

logger = logging.getLogger(__name__)


class _ApiBase:
    """Routes a generated facade call either straight out or through an open transaction."""

    #: transaction participant id, or ``None`` for a server that is not a participant
    _PARTICIPANT: str | None = APPLICATION_SERVER_PARTICIPANT

    def __init__(self, client: "Openbis", path: str, transport: Any = None) -> None:
        self._client = client
        self._path = path
        # The DSS runs on its own host and port, so it cannot share the AS transport.
        self._transport = transport

    def _session_token(self) -> str:
        return self._client.require_token()

    def _call(self, method: str, params: list[Any], return_type: str | None) -> Any:
        transaction = self._client.current_transaction
        if transaction is not None and self._PARTICIPANT is not None:
            return transaction.execute_operation(self._PARTICIPANT, method, params)
        transport = self._transport or self._client.transport
        return transport.call(self._path, method, params)


class ApplicationServerApi(_ApiBase, GeneratedApplicationServerApi):
    """The 157 generated AS methods, mirroring ``IApplicationServerApi``."""

    _PARTICIPANT = APPLICATION_SERVER_PARTICIPANT


class DataStoreServerApi(_ApiBase, GeneratedDataStoreServerApi):
    """The generated DSS methods.

    The DSS is not a transaction participant — the Java client gives it a plain stub while only
    the AS and the AFS get a transactional proxy — so these calls always go straight to the DSS.
    """

    _PARTICIPANT = None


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
        afs_url: str | None = None,
    ) -> None:
        self.transport = Transport(
            url, verify_certificates=verify_certificates, timeout=timeout, client=self
        )
        self.token: str | None = token
        self._interactive_session_key: str | None = None
        self._transaction: Transaction | None = None

        self.v3 = ApplicationServerApi(self, AS_PATH)
        self._dss_transport = (
            Transport(
                dss_url, verify_certificates=verify_certificates, timeout=timeout, client=self
            )
            if dss_url
            else None
        )
        self.dss = DataStoreServerApi(self, DSS_PATH, self._dss_transport)
        self._afs_url = afs_url
        self._afs: Any = None

    @property
    def dss_transport(self) -> Transport:
        """Where DSS requests go: the ``dss_url`` given, otherwise the application server's host."""
        return self._dss_transport or self.transport

    # -- session ---------------------------------------------------------------

    def login(self, username: str, password: str) -> str:
        token = self.transport.call(AS_PATH, "login", [username, password], as_objects=False)
        if not token:
            raise NotLoggedIn(f"Login failed for user '{username}'.")
        self.token = str(token)
        return self.token

    def login_as(self, username: str, password: str, as_user: str) -> str:
        """Log in as ``as_user`` using an administrator's credentials.

        Returns the session token for the impersonated user.
        """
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
        """Whether the current token is still valid on the server."""
        if self.token is None:
            return False
        return bool(
            self.transport.call(AS_PATH, "isSessionActive", [self.token], as_objects=False)
        )

    def require_token(self) -> str:
        """The session token, raising :class:`NotLoggedIn` if there is none.

        Used by every API call, so a missing login fails with a clear message rather
        than an authorization error from the server.
        """
        if not self.token:
            raise NotLoggedIn("Not logged in - call login() first.")
        return self.token

    # -- transactions ----------------------------------------------------------

    def set_interactive_session_key(self, key: str) -> None:
        """Set the key matching the server's ``api.v3.transaction.interactive-session-key``."""
        self._interactive_session_key = key

    @property
    def interactive_session_key(self) -> str | None:
        """The configured key, which the AFS client also needs to join a transaction."""
        return self._interactive_session_key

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

    @property
    def afs(self) -> Any:
        """The AFS file-store client.

        Created on first use so a connection that never touches files pays nothing. Its calls go
        straight to the AFS server, except inside a transaction, where they are routed through the
        coordinator against the ``afs-server`` participant.
        """
        if self._afs is None:
            if self._afs_url is None:
                raise LLPybisError(
                    "No AFS URL configured; pass afs_url= to Openbis() "
                    "(the server reports it as api.v3.transaction.participant.afs-server.url)"
                )
            from .afs import AfsClient

            self._afs = AfsClient(
                self._afs_url,
                self,
                verify_certificates=self.transport.verify_certificates,
                timeout=self.transport.timeout,
            )
        return self._afs

    # -- misc ------------------------------------------------------------------

    def dto_class_for(self, json_type: str) -> type[DtoBase] | None:
        """The class a response object of this wire ``@type`` is rebuilt as."""
        return class_for(json_type)

    def get_server_information(self) -> Any:
        """The server's own description: version, capabilities and configured limits.

        Returned as a plain dict, not a DTO.
        """
        return self.transport.call(
            AS_PATH, "getServerInformation", [self.require_token()], as_objects=False
        )

    def __repr__(self) -> str:
        state = "connected" if self.token else "not logged in"
        return f"Openbis({self.transport.base_url!r}, {state})"
