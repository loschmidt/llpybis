"""The AFS file-store client: chunk codec, request shape and transaction routing."""

from __future__ import annotations

import pytest

from llpybis.afs import AfsClient, File
from llpybis.afs.chunk import decode_chunks, encode_chunks_as_bytes


def test_chunk_codec_round_trips():
    chunks = [{"owner": "O", "source": "/f.txt", "offset": 7, "limit": 5, "data": b"hello"}]
    decoded = decode_chunks(encode_chunks_as_bytes(chunks))[0]
    assert decoded["owner"] == "O"
    assert decoded["source"] == "/f.txt"
    assert decoded["offset"] == 7
    assert decoded["limit"] == 5
    assert decoded["data"] == b"hello"


def test_chunk_codec_handles_empty_data():
    chunks = [{"owner": "O", "source": "/f", "offset": 0, "limit": 0, "data": b""}]
    decoded = decode_chunks(encode_chunks_as_bytes(chunks))[0]
    assert decoded["data"] in (b"", None)


def test_file_fields_follow_the_servers_order():
    """The server sends owner, path, name, directory, size, lastModified - tab separated."""
    entry = File(*"OWNER\t/a/b.txt\tb.txt\tfalse\t57\t1790010719098".split("\t"))
    assert entry.owner == "OWNER"
    assert entry.path == "/a/b.txt"
    assert entry.name == "b.txt"
    assert entry.is_directory is False
    assert entry.byte_size == 57


def test_directory_entry_is_recognised():
    entry = File(*"OWNER\t/sub\tsub\ttrue\t\t1".split("\t"))
    assert entry.is_directory is True
    assert entry.byte_size == 0


class FakeClient:
    """Stands in for Openbis so the request shape can be asserted without a server."""

    def __init__(self, key=None, transaction=None):
        self._key = key
        self._transaction = transaction

    def require_token(self) -> str:
        return "tok"

    @property
    def interactive_session_key(self):
        return self._key

    @property
    def current_transaction(self):
        return self._transaction


class FakeTransaction:
    transaction_id = "tx-1"


def client(**kwargs) -> AfsClient:
    return AfsClient("https://host/afs-server", FakeClient(**kwargs))


def test_url_gets_the_api_suffix():
    assert client()._url == "https://host/afs-server/api"
    assert AfsClient("https://host/afs/api", FakeClient())._url == "https://host/afs/api"


def test_params_carry_the_session_token():
    params = client()._params("list", owner="O", source="/")
    assert params["sessionToken"] == "tok"
    assert params["method"] == "list"
    assert params["owner"] == "O"


def test_booleans_are_lowercased_for_java():
    """Java parses these; a Python ``True`` would arrive as "True" and fail."""
    params = client()._params("list", recursively=True, trash=False)
    assert params["recursively"] == "true"
    assert params["trash"] == "false"


def test_transaction_adds_the_keys_pybis_leaves_out():
    """pybis comments interactiveSessionKey/transactionManagerKey out, so it cannot join a 2PC."""
    params = client(key="isk", transaction=FakeTransaction())._params("write")
    assert params["interactiveSessionKey"] == "isk"
    assert params["transactionManagerKey"] == "tx-1"


def test_no_transaction_means_no_transaction_key():
    params = client(key="isk")._params("list")
    assert "transactionManagerKey" not in params
    assert params["interactiveSessionKey"] == "isk"


@pytest.mark.parametrize(
    "method,verb",
    [("list", "GET"), ("hash", "GET"), ("read", "POST"), ("write", "POST"),
     ("copy", "POST"), ("delete", "DELETE")],
)
def test_each_operation_uses_the_verb_the_server_accepts(method: str, verb: str):
    """The server answers "Invalid HTTP method" for anything else."""
    assert AfsClient.VERBS[method] == verb
