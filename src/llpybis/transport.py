"""JSON-RPC transport for the openBIS V3 API."""

from __future__ import annotations

import json
import logging
from typing import Any

import requests
import urllib3

from .errors import ConnectionFailed, ServerError
from .serialization import parse_response, serialize, to_objects

logger = logging.getLogger(__name__)

AS_PATH = "/openbis/openbis/rmi-application-server-v3.json"
# The DSS runs on its own host/port; this path is relative to the data-store URL, not the AS.
DSS_PATH = "/datastore_server/rmi-data-store-server-v3.json"
TRANSACTION_COORDINATOR_PATH = "/openbis/openbis/rmi-transaction-coordinator.json"


class Transport:
    """Posts JSON-RPC calls and turns responses into generated DTO instances."""

    def __init__(
        self,
        base_url: str,
        verify_certificates: bool = True,
        timeout: float | None = 15,
        client: Any = None,
    ) -> None:
        #: the owning client, attached to every object a response is rebuilt into
        self.client = client
        self.base_url = base_url.rstrip("/")
        self.verify_certificates = verify_certificates
        self.timeout = timeout
        self._session = requests.Session()
        self._request_id = 0
        if not verify_certificates:
            # Caller has explicitly opted out of certificate checking (self-signed dev server);
            # urllib3's InsecureRequestWarning would otherwise fire on every request.
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def url_for(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def call(self, path: str, method: str, params: list[Any], as_objects: bool = True) -> Any:
        """Invoke one V3 method and return its result.

        ``params`` may contain generated DTOs; they are encoded with ``@type``/``@id`` on the way
        out and rebuilt into objects on the way back.
        """
        self._request_id += 1
        request = {
            "jsonrpc": "2.0",
            "id": str(self._request_id),
            "method": method,
            "params": serialize(params),
        }

        url = self.url_for(path)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug("-> %s %s", method, json.dumps(request["params"])[:2000])

        try:
            response = self._session.post(
                url,
                data=json.dumps(request),
                headers={"Content-Type": "application/json"},
                verify=self.verify_certificates,
                timeout=self.timeout,
            )
        except requests.exceptions.SSLError as exc:
            raise ConnectionFailed(
                f"Certificate validation failed for {url}. Pass verify_certificates=False "
                "when using self-signed certificates."
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise ConnectionFailed(f"Could not reach the openBIS server at {url}: {exc}") from exc

        if not response.ok:
            raise ServerError(
                f"{method} failed: HTTP {response.status_code} {response.reason}",
                data=response.text[:4000],
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise ServerError(f"{method} returned a non-JSON response", response.text[:4000]) from exc

        if "error" in payload:
            error = payload["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise ServerError(f"{method} failed: {message}", data=error)
        if "result" not in payload:
            raise ServerError(f"{method} returned neither result nor error", data=payload)

        result = parse_response(payload["result"])
        return to_objects(result, self.client) if as_objects else result
