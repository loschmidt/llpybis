#   Copyright ETH 2023 - 2024 Zürich, Scientific IT Services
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
"""Downloading data set files with the DSS fast-download protocol (version 2).

The DSS only opens the session (``createFastDownloadSession``); the bytes come from its file-transfer
servlet, which is driven in five steps: ``startDownloadSession``, ``queue`` the chunk ranges,
``download`` chunks on each stream in parallel, re-``queue`` the ones that failed, and
``finishDownloadSession``. Each chunk is a self-describing binary frame (see :func:`decode_chunk`)
written at its offset, so chunks may arrive in any order.

Adapted from pybis ``api-openbis-python3-pybis/src/python/pybis/fast_download.py`` (Apache-2.0,
ETH Zürich) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763``. The protocol steps, frame layout and retry limits are
unchanged. Modified: typed DTOs and the generated ``createFastDownloadSession`` instead of a raw
request; file ids carry the in-data-set path and items are named ``<permId>/<path>``, as in the Java
``FastDownloader``; the servlet is reached on the DSS host uploads use; protocol v2 only; a failed
HTTP ``download`` is retried; paths escaping the destination are refused.
"""

from __future__ import annotations

import binascii
import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .._generated import dto
from ..errors import LLPybisError
from ..transport import Transport

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = 2
#: consecutive failed ``download`` calls a stream tolerates, and HTTP retries per request
REQUEST_RETRIES = 3
#: passes over the remaining chunks, and re-downloads of one chunk with a bad payload
DOWNLOAD_RETRIES = 3
DEFAULT_STREAMS = 4


@dataclass(frozen=True)
class Chunk:
    sequence_number: int
    download_item_id: str
    is_directory: bool
    file_path: str
    file_offset: int
    payload: bytes


@dataclass(frozen=True)
class InvalidChunk:
    """A frame failing its checksum; ``sequence_number`` is known only when the header is intact."""

    reason: str
    sequence_number: int | None = None


def decode_chunk(data: bytes) -> Chunk | InvalidChunk:
    """Parse one frame: a fixed header, two variable strings, a CRC32 of all that, the payload and
    its CRC32. Integers are big-endian."""
    fixed = 4 + 2 + 1 + 2 + 8 + 4
    if len(data) < fixed:
        return InvalidChunk("HEADER")
    sequence_number = int.from_bytes(data[0:4], "big")
    item_id_length = int.from_bytes(data[4:6], "big")
    is_directory = bool(data[6])
    path_length = int.from_bytes(data[7:9], "big")
    file_offset = int.from_bytes(data[9:17], "big")
    payload_length = int.from_bytes(data[17:21], "big")
    header_end = fixed + item_id_length + path_length
    if len(data) < header_end + 8 or binascii.crc32(data[:header_end]) != int.from_bytes(
        data[header_end:header_end + 8], "big"
    ):
        return InvalidChunk("HEADER")
    try:
        item_id = data[fixed:fixed + item_id_length].decode("utf8")
        file_path = data[fixed + item_id_length:header_end].decode("utf8")
    except UnicodeDecodeError:
        return InvalidChunk("HEADER")
    payload_start = header_end + 8
    payload_end = payload_start + payload_length
    payload = data[payload_start:payload_end]
    if len(payload) != payload_length or binascii.crc32(payload) != int.from_bytes(
        data[payload_end:payload_end + 8], "big"
    ):
        return InvalidChunk("PAYLOAD", sequence_number)
    return Chunk(sequence_number, item_id, is_directory, file_path, file_offset, payload)


def local_path(destination: Path, file_path: str, create_default_folders: bool) -> Path:
    """Where a data set file lands; without default folders the ``original/DEFAULT/`` prefix
    openBIS stores files under is dropped. Paths escaping ``destination`` are refused."""
    if not create_default_folders:
        for prefix in ("original/", "DEFAULT/"):
            if file_path.startswith(prefix):
                file_path = file_path[len(prefix):]
    target = (destination / file_path).resolve()
    if not target.is_relative_to(destination.resolve()):
        raise LLPybisError(f"Refusing to write {file_path!r} outside {destination}")
    return target


def _body(method: str, **params: Any) -> dict[str, list[str]]:
    """The file-transfer servlet's request shape: every value is a one-element string list."""
    body = {"version": [str(PROTOCOL_VERSION)], "method": [method]}
    for key, value in params.items():
        body[key] = [json.dumps(value) if isinstance(value, list) else str(value)]
    return body


class _Budget:
    """The number of ``download`` calls one pass may make, shared by its streams."""

    def __init__(self, calls: int) -> None:
        self._left = calls
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self._left <= 0:
                return False
            self._left -= 1
            return True

    def add(self) -> None:
        with self._lock:
            self._left += 1

    def stop(self) -> None:
        with self._lock:
            self._left = 0


class FastDownload:
    """One download of files of one data set into ``destination``."""

    def __init__(
        self,
        client: Any,
        perm_id: str,
        files: Sequence[str],
        destination: Path,
        create_default_folders: bool = True,
        streams: int = DEFAULT_STREAMS,
    ) -> None:
        if not files:
            raise LLPybisError("please provide at least one file")
        self._client = client
        self._perm_id = perm_id
        self._files = list(files)
        self._destination = destination
        self._create_default_folders = create_default_folders
        self._streams = streams
        transport: Transport = client.dss_transport
        self._transport = transport
        self._verify = transport.verify_certificates
        self._timeout = transport.timeout
        self._session = requests.Session()
        retries = Retry(total=REQUEST_RETRIES, backoff_factor=1, status_forcelist=[502, 503, 504])
        self._session.mount(transport.base_url, HTTPAdapter(max_retries=retries))
        self._lock = threading.Lock()

    def download(self, wait_until_finished: bool = True) -> threading.Thread | None:
        """Open the session and queue every file, then fetch the chunks.

        Fetching runs in a thread; unless waiting, it is returned and a failure is only logged.
        """
        file_ids = [
            dto.DataSetFilePermId(dataSetId=dto.DataSetPermId(permId=self._perm_id), filePath=path)
            for path in self._files
        ]
        options = dto.FastDownloadSessionOptions(wishedNumberOfStreams=self._streams)
        session = self._client.dss.createFastDownloadSession(file_ids, options)
        url = self._on_dss_host(str(session.getDownloadUrl()))
        item_ids = [
            f"{self._perm_id}/{file_id.getFilePath()}" for file_id in session.getFiles() or []
        ]
        if not item_ids:
            raise LLPybisError(f"No access to the files of data set {self._perm_id}")

        started = self._post(url, _body(
            "startDownloadSession",
            userSessionId=session.getFileTransferUserSessionId(),
            downloadItemIds=item_ids,
            wishedNumberOfStreams=self._streams,
        )).json()
        _raise_on_error(started)
        session_id = started["downloadSessionId"]
        ranges: dict[str, str] = started["ranges"]
        self._queue(url, session_id, list(ranges.values()))

        errors: list[BaseException] = []

        def run() -> None:
            try:
                self._fetch(url, session_id, list(started["streamIds"]), ranges)
            except BaseException as exc:  # noqa: BLE001 - handed to the caller's thread
                errors.append(exc)
                if not wait_until_finished:
                    logger.error("Download of data set %s failed: %s", self._perm_id, exc)

        thread = threading.Thread(target=run, name=f"fast-download-{self._perm_id}", daemon=True)
        thread.start()
        if not wait_until_finished:
            return thread
        thread.join()
        if errors:
            raise errors[0]
        return None

    def _on_dss_host(self, url: str) -> str:
        """The servlet URL the DSS reports is built from its ``download-url`` setting, which may be
        an address only reachable inside its network; keep the path, use the host uploads use."""
        return self._transport.url_for(urlsplit(url).path)

    def _post(
        self, url: str, body: dict[str, list[str]], check: bool = True
    ) -> requests.Response:
        try:
            response = self._session.post(
                url, data=json.dumps(body), verify=self._verify, timeout=self._timeout
            )
        except requests.exceptions.RequestException as exc:
            raise LLPybisError(f"Fast download request to {url} failed: {exc}") from exc
        if check and not response.ok:
            raise LLPybisError(
                f"Fast download request {body['method'][0]} failed: HTTP {response.status_code}"
            )
        return response

    def _queue(self, url: str, session_id: str, ranges: Sequence[str]) -> None:
        self._post(url, _body("queue", downloadSessionId=session_id, ranges=", ".join(ranges)))

    def _fetch(
        self, url: str, session_id: str, stream_ids: Sequence[Any], ranges: dict[str, str]
    ) -> None:
        bounds = [tuple(int(n) for n in r.split(":")) for r in ranges.values()]
        pending = set(range(min(b[0] for b in bounds), max(b[1] for b in bounds) + 1))
        try:
            for attempt in range(1, DOWNLOAD_RETRIES + 1):
                budget = _Budget(len(pending))
                errors: list[BaseException] = []
                threads = [
                    threading.Thread(
                        target=self._stream,
                        args=(url, session_id, stream_id, budget, pending, errors),
                        daemon=True,
                    )
                    for stream_id in stream_ids
                ]
                for thread in threads:
                    thread.start()
                for thread in threads:
                    thread.join()
                if not pending:
                    return
                if errors:
                    raise errors[0]
                if attempt == DOWNLOAD_RETRIES:
                    raise LLPybisError(
                        f"{len(pending)} chunk(s) still missing after {attempt} attempts"
                    )
                self._queue(url, session_id, [f"{n}:{n}" for n in sorted(pending)])
        finally:
            try:
                self._post(url, _body("finishDownloadSession", downloadSessionId=session_id))
            except LLPybisError as exc:
                logger.warning("Could not close download session %s: %s", session_id, exc)

    def _stream(
        self,
        url: str,
        session_id: str,
        stream_id: Any,
        budget: _Budget,
        pending: set[int],
        errors: list[BaseException],
    ) -> None:
        body = _body(
            "download", downloadSessionId=session_id, numberOfChunks=1, downloadStreamId=stream_id
        )
        bad_payloads: dict[int, int] = {}
        failures = 0
        try:
            while budget.take():
                response = self._post(url, body, check=False)
                content = response.content
                chunk = decode_chunk(content) if response.ok else InvalidChunk("HTTP")
                if isinstance(chunk, Chunk):
                    failures = 0
                    self._save(chunk)
                    with self._lock:
                        pending.discard(chunk.sequence_number)
                    continue
                error = _json_error(content)
                if error is not None and error.get("retriable") is False:
                    raise LLPybisError(f"Fast download failed: {error.get('error')}")
                if error is None and chunk.sequence_number is not None:
                    number = chunk.sequence_number
                    bad_payloads[number] = bad_payloads.get(number, 0) + 1
                    if bad_payloads[number] > DOWNLOAD_RETRIES:
                        raise LLPybisError("Received incorrect payload multiple times. Aborting.")
                    self._queue(url, session_id, [f"{number}:{number}"])
                    budget.add()
                if failures >= REQUEST_RETRIES:
                    raise LLPybisError("Consecutive download calls to the server failed.")
                time.sleep(2 ** failures)
                failures += 1
        except BaseException as exc:  # noqa: BLE001 - reported by the pass that started us
            budget.stop()
            with self._lock:
                errors.append(exc)

    def _save(self, chunk: Chunk) -> None:
        target = local_path(self._destination, chunk.file_path, self._create_default_folders)
        if chunk.is_directory:
            target.mkdir(parents=True, exist_ok=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch(exist_ok=True)
        with target.open("rb+") as handle:
            handle.seek(chunk.file_offset)
            handle.write(chunk.payload)


def _json_error(content: bytes) -> dict[str, Any] | None:
    """The servlet answers a failed ``download`` with a JSON object instead of a frame."""
    try:
        parsed = json.loads(content)
    except (ValueError, UnicodeDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _raise_on_error(response: Any) -> None:
    if isinstance(response, dict) and "error" in response:
        error = response["error"]
        message = error.get("message", error) if isinstance(error, dict) else error
        raise LLPybisError(f"Fast download failed: {message}")
