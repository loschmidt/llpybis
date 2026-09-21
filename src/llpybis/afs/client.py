"""Client for the openBIS AFS file store.

Adapted from pybis (``pybis/afs/afs_client.py``, Apache-2.0, ETH Zürich). The wire protocol is
unchanged — GET with query parameters for metadata operations, POST with the binary chunk codec
for ``read``/``write`` — but two things differ:

* **Transactions work.** pybis has ``interactiveSessionKey`` and ``transactionManagerKey``
  commented out in every one of its thirteen request builders, so its AFS client cannot take part
  in a two-phase commit. Here, a call made while a transaction is open is routed through the
  transaction coordinator against the ``afs-server`` participant, exactly as the Java client does;
  outside a transaction it goes straight to the AFS server.
* One request builder and one error handler serve every method, rather than being repeated.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, NamedTuple

import requests

from ..errors import ConnectionFailed, LLPybisError
from .chunk import decode_chunks, encode_chunks_as_bytes

if TYPE_CHECKING:
    from ..client import Openbis

#: The server writes a file listing as tab-separated fields, one file per line.
FILE_ARRAY_SEPARATOR = "\n"
FILE_SEPARATOR = "\t"

DEFAULT_CHUNK_SIZE = 1024 * 1024 * 10


class File(NamedTuple):
    """One entry of a directory listing.

    The server writes the fields in this order, tab-separated:
    ``owner, path, name, directory, size, lastModifiedTime``.
    """

    owner: str
    path: str
    name: str
    directory: str
    size: str = ""
    lastModifiedTime: str = ""

    @property
    def is_directory(self) -> bool:
        return str(self.directory).lower() == "true"

    @property
    def byte_size(self) -> int:
        return int(self.size) if str(self.size).isdigit() else 0


class AfsClient:
    """File operations against the AFS server.

    ``owner`` is the entity the files belong to — a sample or experiment permId.
    """

    def __init__(
        self,
        url: str,
        client: "Openbis",
        verify_certificates: bool = True,
        max_chunk_size: int = DEFAULT_CHUNK_SIZE,
        timeout: float | None = None,
    ) -> None:
        self._url = url if url.endswith("/api") else url.rstrip("/") + "/api"
        self._client = client
        self._verify = verify_certificates
        self._max_chunk_size = max_chunk_size
        self._timeout = timeout
        self._session = requests.Session()

    # -- request plumbing ------------------------------------------------------

    def _params(self, method: str, **extra: Any) -> dict[str, Any]:
        """Query parameters shared by every call.

        Inside a transaction the AFS server needs the interactive session key and the transaction
        id, which is how it joins the two-phase commit the AS coordinates. pybis leaves both
        commented out, so its AFS client cannot take part in one.
        """
        params: dict[str, Any] = {
            "sessionToken": self._client.require_token(),
            "method": method,
        }
        key = self._client.interactive_session_key
        if key is not None:
            params["interactiveSessionKey"] = key
        transaction = self._client.current_transaction
        if transaction is not None:
            params["transactionManagerKey"] = transaction.transaction_id
        for key, value in extra.items():
            if value is None:
                continue
            # Java parses these, so a Python True must not become "True".
            params[key] = str(value).lower() if isinstance(value, bool) else value
        return params

    #: The verb each operation is served under; the server rejects any other.
    VERBS = {
        "isSessionValid": "GET", "list": "GET", "preview": "GET", "free": "GET", "hash": "GET",
        "read": "POST", "write": "POST", "create": "POST", "copy": "POST", "move": "POST",
        "truncate": "POST", "snapshot": "POST",
        "delete": "DELETE",
    }

    def _request(self, method: str, data: bytes | None = None, **extra: Any) -> requests.Response:
        verb = self.VERBS.get(method, "GET")
        params = self._params(method, **extra)
        try:
            return self._session.request(
                verb,
                self._url,
                params=params,
                # A mutation with no binary payload repeats the parameters as the body, which is
                # what the server's form handling expects.
                data=data if data is not None else (params if verb != "GET" else None),
                verify=self._verify,
                timeout=self._timeout,
                stream=True,
            )
        except requests.exceptions.RequestException as exc:
            raise ConnectionFailed(f"Could not reach the AFS server at {self._url}: {exc}") from exc

    def _get(self, method: str, **extra: Any) -> requests.Response:
        return self._request(method, **extra)

    def _post(self, method: str, data: bytes, **extra: Any) -> requests.Response:
        return self._request(method, data, **extra)

    @staticmethod
    def _check(response: requests.Response, operation: str) -> None:
        """Raise the server's own message, which is buried in a nested error envelope."""
        if response.ok:
            return
        try:
            payload = json.loads(response.text)
            message = payload["error"][1]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            message = response.text[:500] or f"HTTP {response.status_code}"
        raise LLPybisError(f"AFS {operation} failed: {message}")

    # -- session ---------------------------------------------------------------

    def is_session_valid(self) -> bool:
        try:
            with self._get("isSessionValid") as response:
                return response.ok and response.content.decode("utf-8").strip().lower() == "true"
        except LLPybisError:
            return False

    # -- metadata --------------------------------------------------------------

    def list(self, owner: str, source: str, recursively: bool = False) -> list[File]:
        """Files under ``source``. A missing path lists as empty, as it does in pybis."""
        with self._get("list", owner=owner, source=source, recursively=recursively) as response:
            if not response.ok:
                if "NoSuchFileException" in response.text:
                    return []
                self._check(response, "list")
            text = response.text
            if not text:
                return []
            return [
                File(*entry.split(FILE_SEPARATOR))
                for entry in text.split(FILE_ARRAY_SEPARATOR)
                if entry
            ]

    def exists(self, owner: str, source: str) -> bool:
        return bool(self.list(owner, source))

    def preview(self, owner: str, source: str) -> bytes:
        """A JPEG preview, for the image types the server whitelists."""
        with self._get("preview", owner=owner, source=source) as response:
            self._check(response, "preview")
            return bytes(response.content)

    def free(self, owner: str, source: str) -> Any:
        with self._get("free", owner=owner, source=source) as response:
            self._check(response, "free")
            return json.loads(response.text)

    def hash(self, owner: str, source: str) -> str:
        """The file's MD5, lowercase hexadecimal."""
        with self._get("hash", owner=owner, source=source) as response:
            self._check(response, "hash")
            return response.text.strip().strip('"')

    # -- content ---------------------------------------------------------------

    def read(self, owner: str, source: str, offset: int = 0, limit: int | None = None) -> bytes:
        """Read ``limit`` bytes from ``offset``; the whole file when ``limit`` is omitted.

        The server rejects a limit longer than what remains, so an omitted limit is resolved from
        the file's listed size rather than defaulting to the chunk maximum.
        """
        if limit is None:
            limit = self._size_of(owner, source) - offset
            if limit <= 0:
                return b""
        payload = encode_chunks_as_bytes(
            [{"owner": owner, "source": source, "offset": offset, "limit": limit, "data": []}]
        )
        with self._post("read", payload) as response:
            self._check(response, "read")
            decoded = decode_chunks(response.content)
            data = decoded[0]["data"] if decoded else b""
            return bytes(data or b"")

    def _size_of(self, owner: str, source: str) -> int:
        """The file's size, from its listing entry."""
        wanted = source if source.startswith("/") else "/" + source
        for entry in self.list(owner, source):
            if entry.path == wanted or entry.name == source.lstrip("/"):
                return entry.byte_size
        raise LLPybisError(f"AFS read failed: no such file {source!r} for owner {owner!r}")

    def write(self, owner: str, source: str, data: bytes, offset: int = 0) -> bool:
        """Write ``data`` at ``offset``, splitting it across the server's chunk limit."""
        position = offset
        for start in range(0, max(len(data), 1), self._max_chunk_size):
            piece = data[start : start + self._max_chunk_size]
            payload = encode_chunks_as_bytes(
                [
                    {
                        "owner": owner,
                        "source": source,
                        "offset": position,
                        "limit": len(piece),
                        "data": piece,
                    }
                ]
            )
            with self._post("write", payload) as response:
                self._check(response, "write")
            position += len(piece)
        return True

    # -- structure -------------------------------------------------------------

    def create(self, owner: str, source: str, is_directory: bool = False) -> bool:
        with self._get("create", owner=owner, source=source, directory=is_directory) as response:
            self._check(response, "create")
            return True

    def delete(self, owner: str, source: str, trash: bool = True) -> bool:
        with self._get("delete", owner=owner, source=source, trash=trash) as response:
            self._check(response, "delete")
            return True

    def copy(
        self, source_owner: str, source: str, target_owner: str, target: str
    ) -> bool:
        with self._get(
            "copy",
            sourceOwner=source_owner,
            source=source,
            targetOwner=target_owner,
            target=target,
        ) as response:
            self._check(response, "copy")
            return True

    def move(
        self, source_owner: str, source: str, target_owner: str, target: str
    ) -> bool:
        with self._get(
            "move",
            sourceOwner=source_owner,
            source=source,
            targetOwner=target_owner,
            target=target,
        ) as response:
            self._check(response, "move")
            return True

    def truncate(self, owner: str, source: str, size: int) -> bool:
        with self._get("truncate", owner=owner, source=source, size=size) as response:
            self._check(response, "truncate")
            return True

    # -- convenience -----------------------------------------------------------

    def upload(self, owner: str, source: str, path: Any) -> bool:
        """Upload a local file."""
        from pathlib import Path

        return self.write(owner, source, Path(path).read_bytes())

    def download(self, owner: str, source: str, destination: Any) -> Any:
        """Download to a local path, returning it."""
        from pathlib import Path

        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.read(owner, source))
        return target

    def __repr__(self) -> str:
        return f"AfsClient({self._url!r})"
