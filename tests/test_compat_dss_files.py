"""DSS file access on ``DataSet``: listing, links, fast download, archiving."""

from __future__ import annotations

import binascii
import json
from pathlib import Path
from typing import Any

import pytest

from llpybis._generated import dto
from llpybis.compat import fast_download
from llpybis.compat.entities import DataSet
from llpybis.compat.fast_download import Chunk, FastDownload, InvalidChunk, decode_chunk, local_path
from llpybis.errors import LLPybisError

PERM = "20260101-1"


def encode_chunk(
    sequence: int, path: str, offset: int, payload: bytes, item: str = "item",
    is_directory: bool = False,
) -> bytes:
    """The server's frame layout, mirrored from ``decode_chunk``'s documented format."""
    item_b, path_b = item.encode(), path.encode()
    header = (
        sequence.to_bytes(4, "big") + len(item_b).to_bytes(2, "big") + bytes([is_directory])
        + len(path_b).to_bytes(2, "big") + offset.to_bytes(8, "big")
        + len(payload).to_bytes(4, "big") + item_b + path_b
    )
    return (
        header + binascii.crc32(header).to_bytes(8, "big")
        + payload + binascii.crc32(payload).to_bytes(8, "big")
    )


# -- chunk frames -------------------------------------------------------------


def test_chunk_round_trip():
    chunk = decode_chunk(encode_chunk(7, "original/a.txt", 3, b"hello", item="I"))
    assert chunk == Chunk(7, "I", False, "original/a.txt", 3, b"hello")


def test_corrupted_payload_keeps_the_sequence_number_for_a_retry():
    frame = bytearray(encode_chunk(7, "a", 0, b"hello"))
    frame[-10] ^= 0xFF  # inside the payload
    assert decode_chunk(bytes(frame)) == InvalidChunk("PAYLOAD", 7)


@pytest.mark.parametrize("frame", [
    b"",
    b"{\"error\": \"x\"}",
    bytes([0xFF]) + encode_chunk(7, "a", 0, b"hello")[1:],  # header checksum broken
])
def test_broken_header_is_invalid(frame: bytes):
    assert decode_chunk(frame) == InvalidChunk("HEADER")


def test_local_path_strips_default_folders_only_when_asked(tmp_path: Path):
    assert local_path(tmp_path, "original/DEFAULT/a", True) == tmp_path / "original/DEFAULT/a"
    assert local_path(tmp_path, "original/DEFAULT/a", False) == tmp_path / "a"


def test_local_path_refuses_to_escape_the_destination(tmp_path: Path):
    with pytest.raises(LLPybisError, match="outside"):
        local_path(tmp_path, "original/../../evil", True)


# -- the fast-download protocol -------------------------------------------------


class _Response:
    def __init__(self, content: bytes, ok: bool = True) -> None:
        self.content, self.ok, self.status_code = content, ok, 200 if ok else 500

    def json(self) -> Any:
        return json.loads(self.content)


class _FileServer:
    """The file-transfer servlet: one stream, serving queued chunks in order."""

    def __init__(self, chunks: dict[int, bytes], ranges: dict[str, str]) -> None:
        self.chunks = chunks
        self.ranges = ranges
        self.queue: list[int] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        #: frames to hand out instead of the next queued chunk
        self.faults: list[bytes] = []

    def post(self, url: str, data: str, **_kwargs: Any) -> _Response:
        body = json.loads(data)
        method = body["method"][0]
        self.calls.append((url, body))
        assert body["version"] == ["2"]
        if method == "startDownloadSession":
            return _Response(json.dumps({
                "downloadSessionId": "S", "ranges": self.ranges, "streamIds": ["st1"],
            }).encode())
        if method == "queue":
            for part in body["ranges"][0].split(", "):
                low, high = (int(n) for n in part.split(":"))
                self.queue.extend(range(low, high + 1))
            return _Response(b"")
        if method == "download":
            if self.faults:
                return _Response(self.faults.pop(0))
            return _Response(self.chunks[self.queue.pop(0)])
        assert method == "finishDownloadSession"
        return _Response(b"")

    def methods(self) -> list[str]:
        return [body["method"][0] for _url, body in self.calls]


class _Transport:
    base_url = "https://dss.example"
    verify_certificates = True
    timeout = None

    def url_for(self, path: str) -> str:
        return self.base_url + path


class _DownloadClient:
    def __init__(self) -> None:
        self.dss_transport = _Transport()
        self.requested: list[Any] = []
        outer = self

        class Dss:
            def createFastDownloadSession(self, file_ids: Any, options: Any) -> Any:
                outer.requested = file_ids
                return dto.FastDownloadSession(
                    downloadUrl="http://internal:8889/datastore_server/file-transfer",
                    fileTransferUserSessionId="U",
                    files=file_ids,
                )

        self.dss = Dss()


def _run(tmp_path: Path, server: _FileServer, create_default_folders: bool = True) -> None:
    download = FastDownload(
        _DownloadClient(), PERM, ["original/DEFAULT/a.txt"], tmp_path, create_default_folders
    )
    download._session = server  # type: ignore[assignment]
    download.download(wait_until_finished=True)


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fast_download.time, "sleep", lambda _s: None)


def _two_chunk_server() -> _FileServer:
    path = "original/DEFAULT/a.txt"
    return _FileServer(
        {0: encode_chunk(0, path, 0, b"hello "), 1: encode_chunk(1, path, 6, b"world")},
        {f"{PERM}/{path}": "0:1"},
    )


def test_download_writes_chunks_at_their_offsets(tmp_path: Path):
    server = _two_chunk_server()
    _run(tmp_path, server)

    assert (tmp_path / "original/DEFAULT/a.txt").read_bytes() == b"hello world"
    assert server.methods() == [
        "startDownloadSession", "queue", "download", "download", "finishDownloadSession",
    ]


def test_download_talks_to_the_upload_host_and_names_items_like_the_java_client(tmp_path: Path):
    server = _two_chunk_server()
    _run(tmp_path, server)

    urls = {url for url, _body in server.calls}
    assert urls == {"https://dss.example/datastore_server/file-transfer"}
    start = server.calls[0][1]
    assert json.loads(start["downloadItemIds"][0]) == [f"{PERM}/original/DEFAULT/a.txt"]
    assert start["userSessionId"] == ["U"]


def test_download_without_default_folders(tmp_path: Path):
    _run(tmp_path, _two_chunk_server(), create_default_folders=False)
    assert (tmp_path / "a.txt").read_bytes() == b"hello world"
    assert not (tmp_path / "original").exists()


def test_a_bad_payload_is_queued_again(tmp_path: Path):
    server = _two_chunk_server()
    bad = bytearray(encode_chunk(0, "original/DEFAULT/a.txt", 0, b"hello "))
    bad[-10] ^= 0xFF
    server.faults = [bytes(bad)]
    _run(tmp_path, server)

    assert (tmp_path / "original/DEFAULT/a.txt").read_bytes() == b"hello world"
    requeues = [b["ranges"][0] for _u, b in server.calls if b["method"][0] == "queue"]
    assert requeues == ["0:1", "0:0"]


def test_a_non_retriable_error_aborts_and_still_closes_the_session(tmp_path: Path):
    server = _two_chunk_server()
    server.faults = [json.dumps({"retriable": False, "error": "gone"}).encode()]
    with pytest.raises(LLPybisError, match="gone"):
        _run(tmp_path, server)
    assert server.methods()[-1] == "finishDownloadSession"


def test_persistent_failures_give_up(tmp_path: Path):
    server = _two_chunk_server()
    server.faults = [b"not a frame"] * 10
    with pytest.raises(LLPybisError, match="still missing after 3 attempts"):
        _run(tmp_path, server)
    assert server.methods()[-1] == "finishDownloadSession"


# -- DataSet --------------------------------------------------------------------


def _file(path: str, directory: bool = False, size: int = 0, crc: int = 0) -> Any:
    return dto.DataSetFile(
        path=path, directory=directory, fileLength=size, checksumCRC32=crc,
        dataSetPermId=dto.DataSetPermId(permId=PERM),
        dataStore=dto.DataStore(code="DSS1", downloadUrl="https://dss.example"),
    )


FILES = [
    _file("", True), _file("original", True), _file("original/DEFAULT", True),
    _file("original/DEFAULT/a.txt", size=5, crc=-1),
    _file("original/DEFAULT/sub", True),
    _file("original/DEFAULT/sub/b c.txt", size=7),
]


class _DataSetClient:
    def __init__(self) -> None:
        self.dss_transport = _Transport()
        self.calls: list[tuple[str, Any]] = []
        outer = self

        class V3:
            def searchDataStores(self, criteria: Any, options: Any) -> Any:
                kinds = criteria.criteria[0].getDataStoreKinds()
                outer.calls.append(("searchDataStores", kinds))
                code = "AFS1" if kinds == [dto.DataStoreKind.AFS] else "DSS1"
                return dto.SearchResult(objects=[dto.DataStore(code=code)], totalCount=1)

        self.v3 = V3()

    def require_token(self) -> str:
        return "tok"

    def search_files(self, perm_id: Any, start_with: Any = None, count: Any = None) -> Any:
        self.calls.append(("search_files", perm_id))
        return dto.SearchResult(objects=FILES, totalCount=len(FILES))

    def __getattr__(self, name: str) -> Any:
        if name.startswith(("archive", "unarchive", "request", "revoke", "get_")):
            return lambda *args, **kwargs: self.calls.append((name, args, kwargs))
        raise AttributeError(name)


def _stored(client: Any, store: str = "DSS1", kind: str = "PHYSICAL") -> DataSet:
    data = dto.DataSet(
        permId=dto.DataSetPermId(permId=PERM), kind=dto.DataSetKind(kind),
        dataStore=dto.DataStore(code=store),
    )
    return DataSet(client, data=data)


def test_file_list_excludes_directories():
    assert _stored(_DataSetClient()).file_list == [
        "original/DEFAULT/a.txt", "original/DEFAULT/sub/b c.txt",
    ]


def test_dataset_files_df_has_pybis_columns_and_unsigned_checksums():
    pytest.importorskip("pandas")
    df = _stored(_DataSetClient()).get_dataset_files().df
    assert list(df.columns)[:4] == ["dataSetPermId", "dataStore", "downloadUrl", "path"]
    row = df[df["path"] == "original/DEFAULT/a.txt"].iloc[0]
    assert row["checksumCRC32"] == 0xFFFFFFFF
    assert row["dataStore"] == "DSS1"


def test_get_files_applies_the_start_folder():
    pytest.importorskip("pandas")
    df = _stored(_DataSetClient()).get_files(start_folder="/original/DEFAULT/sub")
    assert list(df["pathInDataSet"]) == ["original/DEFAULT/sub", "original/DEFAULT/sub/b c.txt"]


def test_get_file_list_lists_one_level_unless_recursive():
    dataset = _stored(_DataSetClient())
    flat = dataset.get_file_list(recursive=False, start_folder="/original/DEFAULT")
    assert [row["pathInListing"] for row in flat] == ["a.txt", "sub"]
    deep = dataset.get_file_list(start_folder="/original/DEFAULT")
    assert [row["pathInListing"] for row in deep] == ["a.txt", "sub", "sub/b c.txt"]
    assert deep[0]["crc32Checksum"] == 0xFFFFFFFF


def test_file_links_are_quoted_and_carry_the_token():
    links = _stored(_DataSetClient()).file_links
    assert isinstance(links, dict)
    assert links["original/DEFAULT/sub/b c.txt"] == (
        f"https://dss.example/datastore_server/{PERM}/original%2FDEFAULT%2Fsub%2Fb%20c.txt"
        "?sessionID=tok"
    )


def test_an_afs_data_set_points_at_o_afs():
    with pytest.raises(LLPybisError, match="o.afs"):
        _stored(_DataSetClient(), store="AFS1").file_list


def test_an_unsaved_data_set_cannot_be_downloaded():
    dataset = DataSet(_DataSetClient(), type_=dto.DataSetType(code="RAW_DATA"))
    with pytest.raises(LLPybisError, match="saved"):
        dataset.download()


def test_a_link_data_set_cannot_be_downloaded():
    with pytest.raises(NotImplementedError, match="LINK"):
        _stored(_DataSetClient(), kind="LINK").download()


def test_symlinks_need_a_mount():
    with pytest.raises(NotImplementedError, match="SSHFS"):
        _stored(_DataSetClient()).symlink()


def test_download_defaults_to_all_files_under_the_perm_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    seen: dict[str, Any] = {}

    def fake_download(self: Any, wait: bool) -> None:
        seen.update(files=self._files, destination=self._destination, wait=wait)

    monkeypatch.setattr(FastDownload, "download", fake_download)
    dataset = _stored(_DataSetClient())
    target = dataset.download(destination=str(tmp_path))

    assert target == str(tmp_path / PERM) == dataset.download_path
    assert seen == {
        "files": ["original/DEFAULT/a.txt", "original/DEFAULT/sub/b c.txt"],
        "destination": tmp_path / PERM,
        "wait": True,
    }


def test_request_archiving_delegates_and_refreshes():
    client = _DataSetClient()
    dataset = _stored(client)
    assert dataset.request_archiving() is dataset
    assert client.calls[0] == ("request_archiving", (PERM,), {})
    assert client.calls[1][0] == "get_dataSet"


def test_archive_passes_the_removal_flag():
    client = _DataSetClient()
    _stored(client).archive(remove_from_data_store=False)
    assert client.calls == [("archive_datasets", (PERM,), {"remove_from_data_store": False})]
