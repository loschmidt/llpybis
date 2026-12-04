"""Uploading files to the DSS session workspace, which ``createUploadedDataSet`` then registers.

This is pybis's ``upload_files_v3`` protocol: each file is POSTed to the workspace servlet (in
10 MB chunks when larger), under a folder named by a fresh upload id; that id is what the data-set
creation refers to. Directories keep their own name and structure, empty ones included.

Adapted from pybis ``api-openbis-python3-pybis/src/python/pybis/dataset.py``
(``DataSet.upload_files_v3``; Copyright ETH 2018 - 2024 Zürich, Scientific IT Services; Apache
License, Version 2.0) in the openBIS repository https://sissource.ethz.ch/sispub/openbis, commit
``f9a29a8fcf72b93c127aa6d04357fe260b0b1763``. Modified: sequential instead of a queue of worker
threads, and posted through the client's DSS transport.
"""

from __future__ import annotations

import os
import posixpath
import uuid
from pathlib import Path
from typing import Any, Iterator, Sequence

from .._generated import dto
from ..errors import LLPybisError, ServerError

SESSION_WORKSPACE_UPLOAD = "/datastore_server/session_workspace_file_upload"
CHUNK_SIZE = 10 * 1024 * 1024


def upload_to_session_workspace(
    client: Any, paths: Sequence[Path], folder: str | None = None
) -> str:
    """Upload ``paths`` (files or directories) and return the upload id naming their folder.

    ``folder`` names a subfolder of it; several paths default to ``default``.
    """
    if not paths:
        raise LLPybisError(
            "Cannot register a dataset without a file. Please provide at least one file"
        )
    upload_id = str(uuid.uuid4())
    if folder is not None:
        folder = posixpath.join(upload_id, folder)
    else:
        folder = upload_id if len(paths) == 1 else posixpath.join(upload_id, "default")

    transport = client.dss_transport
    url = transport.url_for(SESSION_WORKSPACE_UPLOAD)
    token = client.require_token()

    def post(params: dict[str, Any], data: Any = None) -> Any:
        response = transport._session.post(
            url,
            params={**params, "sessionID": token},
            data=data,
            verify=transport.verify_certificates,
            timeout=transport.timeout,
        )
        if not response.ok:
            raise ServerError(
                f"Upload of {params['filename']} failed: HTTP {response.status_code}",
                data=response.text[:4000],
            )
        return response

    for directory, path in _entries(paths):
        if path is None:
            post({"filename": posixpath.join(folder, directory) + "/", "id": 1,
                  "startByte": 0, "endByte": 0, "emptyFolder": True})
            continue
        name = posixpath.join(folder, directory, path.name)
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size <= CHUNK_SIZE:
                response = post({"filename": name, "id": 1, "startByte": 0, "endByte": size,
                                 "emptyFolder": False}, handle.read())
                received = int(response.json().get("size", -1))
                if received != size:
                    raise LLPybisError(
                        f"size of file uploaded: {size} != data received: {received}"
                    )
                continue
            for count, start in enumerate(range(0, size, CHUNK_SIZE), start=1):
                end = min(start + CHUNK_SIZE - 1, size)
                handle.seek(start)
                post({"filename": name, "id": count, "startByte": start, "endByte": end,
                      "emptyFolder": False}, handle.read(end - start + 1))
    return upload_id


def _entries(paths: Sequence[Path]) -> Iterator[tuple[str, Path | None]]:
    """``(directory inside the upload, file)``; ``file`` is ``None`` for an empty directory."""
    for path in paths:
        path = Path(os.path.expanduser(path))
        if not path.is_dir():
            yield "", path
            continue
        for root, _dirs, files in os.walk(path):
            relative = Path(root).relative_to(path.parent).as_posix()
            if not files:
                yield relative, None
            for file in sorted(files):
                yield relative, Path(root) / file


def dss_data_store(client: Any) -> Any:
    """The first DSS data store, which pybis registers container and link data sets on."""
    criteria = dto.DataStoreSearchCriteria()
    criteria.withKind().setDataStoreKinds([dto.DataStoreKind.DSS])
    stores = client.v3.searchDataStores(criteria, dto.DataStoreFetchOptions()).getObjects() or []
    if not stores:
        raise LLPybisError("No DSS data store is registered with this openBIS")
    return stores[0]


def data_store_codes(client: Any, kind: Any) -> frozenset[str]:
    """Codes of the data stores of ``kind``, looked up once per connection."""
    cache: dict[Any, frozenset[str]] = client.__dict__.setdefault("_data_store_codes", {})
    if kind not in cache:
        criteria = dto.DataStoreSearchCriteria()
        criteria.withKind().setDataStoreKinds([kind])
        stores = client.v3.searchDataStores(criteria, dto.DataStoreFetchOptions()).getObjects()
        cache[kind] = frozenset(str(store.getCode()) for store in stores or [])
    return cache[kind]
