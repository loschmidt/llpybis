"""Two-phase commit against the openBIS transaction coordinator.

The protocol matches the JS (``openbis.js``) and Java (``OpenBIS.java``) clients: begin, then
every ordinary call is tunnelled through ``executeOperation``, then commit or roll back. openBIS
coordinates the AS and AFS participants and uses PostgreSQL ``PREPARE TRANSACTION`` underneath.

The server must have ``api.v3.transaction.enabled = true`` (it defaults to **false**) and the
caller must present the configured ``api.v3.transaction.interactive-session-key``.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any

from .errors import TransactionError
from .transport import TRANSACTION_COORDINATOR_PATH

if TYPE_CHECKING:
    from .client import Openbis

logger = logging.getLogger(__name__)

APPLICATION_SERVER_PARTICIPANT = "application-server"
AFS_SERVER_PARTICIPANT = "afs-server"


class Transaction:
    """An open two-phase-commit transaction.

    Obtained from ``Openbis.transaction()``; usually used as a context manager, which commits on a
    clean exit and rolls back if the block raises.
    """

    def __init__(self, client: "Openbis", interactive_session_key: str) -> None:
        self._client = client
        self._key = interactive_session_key
        self.transaction_id = str(uuid.uuid4())
        self._finished = False

    def _coordinate(self, method: str, extra: list[Any] | None = None) -> Any:
        params = [self.transaction_id, self._client.token, self._key]
        if extra:
            params.extend(extra)
        return self._client.transport.call(
            TRANSACTION_COORDINATOR_PATH, method, params, as_objects=False
        )

    def begin(self) -> "Transaction":
        """Open the transaction on the coordinator.

        Called by the context manager; use ``with client.transaction():`` instead.
        """
        try:
            self._coordinate("beginTransaction")
        except Exception as exc:
            raise TransactionError(
                f"Could not begin a transaction: {exc}. Check that the server sets "
                "api.v3.transaction.enabled = true and that the interactive session key matches "
                "api.v3.transaction.interactive-session-key."
            ) from exc
        logger.debug("transaction %s begun", self.transaction_id)
        return self

    def execute_operation(
        self, participant_id: str, method: str, params: list[Any], as_objects: bool = True
    ) -> Any:
        """Run one call inside this transaction instead of sending it directly.

        ``as_objects=False`` returns the decoded JSON as-is — AFS results are strings, booleans
        and plain maps, not DTOs.
        """
        return self._client.transport.call(
            TRANSACTION_COORDINATOR_PATH,
            "executeOperation",
            [self.transaction_id, self._client.token, self._key, participant_id, method, params],
            as_objects=as_objects,
        )

    def commit(self) -> None:
        """Commit both phases: prepare every participant, then commit them."""
        if self._finished:
            return
        self._coordinate("commitTransaction")
        self._finished = True
        logger.debug("transaction %s committed", self.transaction_id)

    def rollback(self) -> None:
        """Abandon the transaction; nothing it did is persisted."""
        if self._finished:
            return
        self._coordinate("rollbackTransaction")
        self._finished = True
        logger.debug("transaction %s rolled back", self.transaction_id)

    def __enter__(self) -> "Transaction":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        # Detach first: a failing rollback must not leave the client stuck in transaction mode.
        self._client._clear_transaction(self)
        if exc_type is None:
            self.commit()
        else:
            try:
                self.rollback()
            except Exception:
                logger.exception("rollback of transaction %s failed", self.transaction_id)
