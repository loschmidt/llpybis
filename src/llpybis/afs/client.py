#   Copyright ETH 2025 - 2026 Zürich, Scientific IT Services
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#        http://www.apache.org/licenses/LICENSE-2.0
#
#   Unless required by applicable law or agreed to in writing, software
#   distributed under the License is distributed on an "AS IS" BASIS,
#   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#   See the License for the specific language governing permissions and
#   limitations under the License.
#
"""Client for the openBIS AFS file store.

Adapted from pybis ``api-openbis-python3-pybis/src/python/pybis/afs/afs_client.py``
(Apache-2.0, ETH Zürich) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763``. The wire protocol is unchanged — GET with query
parameters for metadata operations, POST with the binary chunk codec for ``read``/``write`` — but
two things differ:

* **Transactions work.** While ``o.transaction()`` is open, every call goes to the AS transaction
  coordinator's ``executeOperation`` against the ``afs-server`` participant, as the Java and JS
  clients do; the AS forwards it to AFS inside the two-phase commit. Outside a transaction a call
  goes straight to the AFS server. pybis's AFS client cannot join a transaction at all.
* One dispatcher serves every method, rather than a request builder per method.
* ``upload_files``/``download_files`` run sequentially over the chunked ``write``/``read``
  instead of pybis's worker-thread queues.
"""

from __future__ import annotations

import base64
import json
import os
import posixpath
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Iterator, Literal, NamedTuple

import requests

from ..dto_base import DtoBase, text_of
from ..errors import ConnectionFailed, LLPybisError
from ..transaction import AFS_SERVER_PARTICIPANT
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
        # Which encoded-chunks form this server accepts; settled on first use.
        self._chunks_encoding: str | None = None

    # -- request plumbing ------------------------------------------------------

    #: The verb each operation is served under; the server rejects any other.
    VERBS = {
        "isSessionValid": "GET", "list": "GET", "preview": "GET", "free": "GET", "hash": "GET",
        "read": "POST", "write": "POST", "create": "POST", "copy": "POST", "move": "POST",
        "truncate": "POST", "snapshot": "POST",
        "delete": "DELETE",
    }

    def _params(self, method: str, **extra: Any) -> dict[str, Any]:
        """Query parameters for a direct call to the AFS server."""
        params: dict[str, Any] = {
            "sessionToken": self._client.require_token(),
            "method": method,
        }
        for key, value in extra.items():
            if value is None:
                continue
            # Java parses these, so a Python True must not become "True".
            params[key] = str(value).lower() if isinstance(value, bool) else value
        return params

    def _call(
        self,
        method: str,
        result: Literal["none", "text", "bytes", "json"],
        missing_ok: bool = False,
        **arguments: Any,
    ) -> Any:
        """Run one AFS operation, directly or inside the open transaction.

        ``arguments`` are keyword-named after the Java ``OperationsAPI`` parameters and must be
        passed in that order: the coordinator matches them positionally. A ``chunks`` argument is
        the binary chunk codec. ``result`` says how to read the answer; both routes return the
        same shape for it.

        ``missing_ok`` turns a missing path into ``None`` instead of an error.
        """
        # An owner may be given as an entity or its permId object; AFS takes the string.
        arguments = {
            k: text_of(v) if isinstance(v, DtoBase) else v for k, v in arguments.items()
        }
        transaction = self._client.current_transaction
        try:
            if transaction is not None:
                return self._call_in_transaction(transaction, method, result, arguments)
            return self._call_directly(method, result, arguments)
        except LLPybisError as exc:
            if missing_ok and "NoSuchFileException" in str(exc):
                return None
            raise

    #: Bytes per write when chunks travel as a JSON number array (~4.6x on the
    #: wire), chosen to stay under a 1 MB proxy body limit with room to spare.
    BYTE_LIST_CHUNK_SIZE = 150 * 1024

    #: Bytes per write when chunks travel as base64 (~1.37x): ~700 KB encoded,
    #: leaving room for the JSON envelope under the same 1 MB limit.
    BASE64_CHUNK_SIZE = 512 * 1024

    #: How this server wants a ``chunks`` argument encoded, once we have found out.
    _CHUNKS_AS_BASE64 = "base64"
    _CHUNKS_AS_BYTE_LIST = "byte-list"

    def _call_in_transaction(
        self, transaction: Any, method: str, result: str, arguments: dict[str, Any]
    ) -> Any:
        """Tunnel the call through the AS coordinator against the ``afs-server`` participant.

        ``TransactionCoordinatorJsonServer.convertEncodedChunksOperationArgument`` differs between
        server builds, and what the two accept is disjoint for anything JSON can carry:

            newer builds: ``byte[]`` or a base64url ``String``
            older builds: ``byte[]`` or a ``List<Number>``

        Each rejects the other's form outright with "Illegal type for operationArgument of encoded
        chunks", so a client that hardcodes one breaks against half of the deployments. Base64 is
        tried first — it is far smaller on the wire, roughly 1.37x the payload against about 4x for
        a JSON number array — and the byte-list form only if the server refuses it. The verdict is
        remembered, so the probe costs one failed call per client at most.
        """
        attempts = (
            [self._chunks_encoding]
            if self._chunks_encoding
            else [self._CHUNKS_AS_BASE64, self._CHUNKS_AS_BYTE_LIST]
        )
        last_error: LLPybisError | None = None
        for encoding in attempts:
            encode = (
                _b64url_encode if encoding == self._CHUNKS_AS_BASE64
                # Java's Number.byteValue() truncates to the low 8 bits, so
                # unsigned 0..255 needs no conversion.
                else list
            )
            args = [
                encode(value) if name == "chunks" else value
                for name, value in arguments.items()
            ]
            try:
                answer = transaction.execute_operation(
                    AFS_SERVER_PARTICIPANT, method, args, as_objects=False
                )
            except LLPybisError as exc:
                if "Illegal type for operationArgument of encoded chunks" not in str(exc):
                    raise LLPybisError(f"AFS {method} failed: {exc}") from exc
                last_error = exc
                continue
            # Only a call that carried chunks says anything about the encoding; remembering
            # the verdict of a list/create/delete would pin base64 on servers that refuse it.
            if "chunks" in arguments:
                self._chunks_encoding = encoding
            if result == "none":
                return None
            if result == "bytes":
                return _b64_decode(answer) if isinstance(answer, str) else bytes(answer or b"")
            if result == "text":
                return "" if answer is None else str(answer)
            return answer

        raise LLPybisError(
            f"AFS {method} failed: this server accepts neither encoded-chunks form this client "
            f"can send (base64 String, List<Number>): {last_error}"
        )

    def _call_directly(self, method: str, result: str, arguments: dict[str, Any]) -> Any:
        body = arguments.pop("chunks", None)
        with self._request(method, body, **arguments) as response:
            if not response.ok and "NoSuchFileException" in response.text:
                raise LLPybisError(f"AFS {method} failed: NoSuchFileException: {response.text[:300]}")
            self._check(response, method)
            if result == "none":
                return None
            if result == "bytes":
                return bytes(response.content)
            if result == "text":
                return response.text
            return json.loads(response.text)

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
        """Whether the AFS server accepts the session token. Always a direct call."""
        try:
            with self._request("isSessionValid") as response:
                return response.ok and response.content.decode("utf-8").strip().lower() == "true"
        except LLPybisError:
            return False

    # -- metadata --------------------------------------------------------------

    def list(self, owner: str, source: str, recursively: bool = False) -> list[File]:
        """Files under ``source``. A missing path lists as empty, as it does in pybis."""
        text = self._call(
            "list", "text", missing_ok=True, owner=owner, source=source, recursively=recursively
        )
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
        data: bytes = self._call("preview", "bytes", owner=owner, source=source)
        return data

    def free(self, owner: str, source: str) -> dict[str, int]:
        """Free and total space on the volume holding ``source``: ``{"free": …, "total": …}``."""
        return _free_space(self._call("free", "json", owner=owner, source=source))

    def hash(self, owner: str, source: str) -> str:
        """The file's MD5, lowercase hexadecimal."""
        text: str = self._call("hash", "text", owner=owner, source=source)
        return text.strip().strip('"')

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
        chunks = encode_chunks_as_bytes(
            [{"owner": owner, "source": source, "offset": offset, "limit": limit, "data": []}]
        )
        encoded: bytes = self._call("read", "bytes", chunks=chunks)
        decoded = decode_chunks(encoded)
        data = decoded[0]["data"] if decoded else b""
        return bytes(data or b"")

    def _size_of(self, owner: str, source: str) -> int:
        """The file's size, from its listing entry."""
        wanted = source if source.startswith("/") else "/" + source
        for entry in self.list(owner, source):
            if entry.path == wanted or entry.name == source.lstrip("/"):
                return entry.byte_size
        raise LLPybisError(f"AFS read failed: no such file {source!r} for owner {owner!r}")

    def _chunk_size(self) -> int:
        """Bytes per write, allowing for what the encoding does to them.

        Inside a transaction the payload is relayed through the AS coordinator as
        JSON, so it must fit whatever body limit sits in front of the AS -- nginx
        defaults to 1 MB, and the AS location often keeps that default even when
        the AFS one is raised. Base64 costs about 1.37x; a server that only
        accepts a ``List<Number>`` turns each byte into up to four characters
        plus a comma. Shrink the chunk to keep the encoded request inside the
        budget either way.
        """
        if self._client.current_transaction is None:
            # Sent straight to AFS as a binary body; nothing inflates it.
            return self._max_chunk_size
        if self._chunks_encoding == self._CHUNKS_AS_BASE64:
            return min(self._max_chunk_size, self.BASE64_CHUNK_SIZE)
        # Either the byte-list form, or not yet known -- assume the expensive one,
        # since guessing high costs a failed oversized request on the first write.
        return min(self._max_chunk_size, self.BYTE_LIST_CHUNK_SIZE)

    def write(self, owner: str, source: str, data: bytes, offset: int = 0) -> bool:
        """Write ``data`` at ``offset``, splitting it across the server's chunk limit."""
        # The chunk size is re-read per piece: the first write may settle the
        # encoding and with it the size, and pieces must neither overlap nor gap.
        start = 0
        position = offset
        while True:
            piece = data[start : start + self._chunk_size()]
            chunks = encode_chunks_as_bytes(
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
            self._call("write", "none", chunks=chunks)
            start += len(piece)
            position += len(piece)
            if start >= len(data):
                return True

    # -- structure -------------------------------------------------------------

    def create(self, owner: str, source: str, is_directory: bool = False) -> bool:
        self._call("create", "none", owner=owner, source=source, directory=is_directory)
        return True

    def delete(self, owner: str, source: str, trash: bool = True) -> bool:
        self._call("delete", "none", owner=owner, source=source, trash=trash)
        return True

    def copy(self, source_owner: str, source: str, target_owner: str, target: str) -> bool:
        self._call(
            "copy", "none",
            sourceOwner=source_owner, source=source, targetOwner=target_owner, target=target,
        )
        return True

    def move(self, source_owner: str, source: str, target_owner: str, target: str) -> bool:
        self._call(
            "move", "none",
            sourceOwner=source_owner, source=source, targetOwner=target_owner, target=target,
        )
        return True

    def truncate(self, owner: str, source: str, size: int) -> bool:
        self._call("truncate", "none", owner=owner, source=source, size=size)
        return True

    def snapshot(self, owner: str, source: str) -> bool:
        text: str = self._call("snapshot", "text", owner=owner, source=source)
        return text.strip().lower() == "true"

    # -- trees -----------------------------------------------------------------

    def upload_files(
        self, owner: str, source_path: str, files: Any, wait_until_finished: bool = True
    ) -> None:
        """Upload local files and directories under ``source_path``. A directory keeps its own
        name and structure, empty subdirectories included. Files are sent one after another, so
        the call always returns once they are all written."""
        names = [files] if isinstance(files, str) else files
        for afs_path, local in _upload_entries(source_path, names):
            if local is None:
                self.create(owner, afs_path, is_directory=True)
                continue
            with open(local, "rb") as handle:
                offset = 0
                while piece := handle.read(self._max_chunk_size):
                    self.write(owner, afs_path, piece, offset)
                    offset += len(piece)

    def download_files(
        self, owner: str, source: str, destination: Any, wait_until_finished: bool = True
    ) -> None:
        """Download everything under ``source`` into ``destination``, keeping the AFS paths."""
        root = Path(destination)
        root.mkdir(parents=True, exist_ok=True)
        for entry in self.list(owner, source, True):
            target = (root / entry.path.lstrip("/")).resolve()
            if not target.is_relative_to(root.resolve()):
                raise LLPybisError(f"Refusing to write {entry.path!r} outside {root}")
            if entry.is_directory:
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            size = entry.byte_size
            with open(target, "wb") as handle:
                for offset in range(0, size, self._max_chunk_size):
                    limit = min(self._max_chunk_size, size - offset)
                    handle.write(self.read(entry.owner or owner, entry.path, offset, limit))

    # -- convenience -----------------------------------------------------------

    def upload(self, owner: str, source: str, path: Any) -> bool:
        """Upload a local file."""
        return self.write(owner, source, Path(path).read_bytes())

    def download(self, owner: str, source: str, destination: Any) -> Any:
        """Download to a local path, returning it."""
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.read(owner, source))
        return target

    def __repr__(self) -> str:
        return f"AfsClient({self._url!r})"


def _upload_entries(
    source_path: str, files: Iterable[Any]
) -> Iterator[tuple[str, str | None]]:
    """``(AFS path, local file)`` per file to upload; the file is ``None`` for an empty
    directory."""
    for name in files:
        name = os.path.expanduser(str(name))
        if not os.path.isdir(name):
            yield posixpath.join(source_path, os.path.basename(name)), name
            continue
        parent = os.path.join(name, os.pardir)
        for root, _dirs, entries in os.walk(name):
            relative = Path(os.path.relpath(root, parent)).as_posix()
            if not entries:
                yield posixpath.join(source_path, relative), None
            for entry in sorted(entries):
                yield posixpath.join(source_path, relative, entry), os.path.join(root, entry)


def _b64url_encode(data: bytes) -> str:
    """URL-safe base64 without padding, the form the coordinator decodes chunk arguments from."""
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64_decode(text: str) -> bytes:
    """Base64 in either alphabet, with or without padding."""
    normalised = text.replace("-", "+").replace("_", "/")
    return base64.b64decode(normalised + "=" * (-len(normalised) % 4))


def _free_space(answer: Any) -> dict[str, int]:
    """The ``FreeSpace`` fields, whichever wrapping they arrive in.

    A direct call answers with a JSON-RPC envelope around a Jackson ``[type, value]`` pair; the
    coordinator answers with the value alone.
    """
    if isinstance(answer, dict) and "result" in answer:
        answer = answer["result"]
    if isinstance(answer, list) and len(answer) == 2 and isinstance(answer[1], dict):
        answer = answer[1]
    if not isinstance(answer, dict):
        raise LLPybisError(f"AFS free returned an unexpected answer: {answer!r}")
    return {k: int(v) for k, v in answer.items() if k in ("free", "total")}
