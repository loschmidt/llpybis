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
    """Records what would be tunnelled through the coordinator, and answers like it."""

    transaction_id = "tx-1"

    def __init__(self, answer=None):
        self.answer = answer
        self.calls: list[tuple] = []

    def execute_operation(self, participant, method, params, as_objects=True):
        self.calls.append((participant, method, params, as_objects))
        return self.answer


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


def test_direct_calls_carry_no_transaction_keys():
    """Outside a transaction nothing marks the call as transactional.

    The AFS server reads interactiveSessionKey as "this call belongs to a transaction", so a
    stray key fails every write with "transaction is marked non-null but is null".
    """
    params = client(key="isk")._params("list")
    assert "transactionManagerKey" not in params
    assert "interactiveSessionKey" not in params


class _NoHttp:
    """A session that fails the test if anything goes straight to the AFS server."""

    def request(self, *args, **kwargs):
        raise AssertionError("a call inside a transaction must not go straight to AFS")


def in_transaction(answer=None) -> tuple[AfsClient, FakeTransaction]:
    transaction = FakeTransaction(answer)
    afs = client(key="isk", transaction=transaction)
    afs._session = _NoHttp()
    return afs, transaction


def test_transaction_routes_through_the_coordinator_as_afs_server():
    """Inside a transaction the AS forwards the call to AFS; the client never contacts AFS."""
    afs, transaction = in_transaction()
    afs.delete("OWNER", "/a.txt", trash=False)

    ((participant, method, params, as_objects),) = transaction.calls
    assert participant == "afs-server"
    assert method == "delete"
    # positional, in OperationsAPI.delete(owner, source, trash) order
    assert params == ["OWNER", "/a.txt", False]
    assert as_objects is False


def test_copy_and_move_arguments_keep_the_java_order():
    afs, transaction = in_transaction()
    afs.copy("A", "/x", "B", "/y")
    afs.move("A", "/x", "B", "/y")
    assert [c[2] for c in transaction.calls] == [["A", "/x", "B", "/y"]] * 2


def test_write_sends_the_chunk_codec_as_base64url():
    """The coordinator decodes `chunks` with Base64.getUrlDecoder()."""
    import base64

    afs, transaction = in_transaction()
    afs.write("OWNER", "/a.txt", b"hello")

    ((_, method, (encoded,), _),) = transaction.calls
    assert method == "write"
    assert "+" not in encoded and "/" not in encoded and "=" not in encoded
    padded = encoded + "=" * (-len(encoded) % 4)
    (chunk,) = decode_chunks(base64.urlsafe_b64decode(padded))
    assert chunk["owner"] == "OWNER" and chunk["source"] == "/a.txt"
    assert bytes(chunk["data"]) == b"hello"


def test_read_decodes_the_base64_chunks_the_coordinator_returns():
    import base64

    reply = encode_chunks_as_bytes(
        [{"owner": "O", "source": "/a", "offset": 0, "limit": 3, "data": b"abc"}]
    )
    afs, _ = in_transaction(answer=base64.b64encode(reply).decode())
    assert afs.read("O", "/a", offset=0, limit=3) == b"abc"


def test_list_parses_the_coordinators_encoded_files():
    """The coordinator returns File[] through FileEncoderDecoder: the same text AFS sends."""
    afs, transaction = in_transaction(answer="O\t/a.txt\ta.txt\tfalse\t5\t1700000000000")
    (entry,) = afs.list("O", "/")
    assert entry.name == "a.txt" and entry.byte_size == 5
    assert transaction.calls[0][2] == ["O", "/", False]


def test_truncate_passes_size_as_a_number():
    """The coordinator widens any Number to the Long that OperationsAPI.truncate takes."""
    afs, transaction = in_transaction()
    afs.truncate("O", "/a", 7)
    assert transaction.calls[0][2] == ["O", "/a", 7]


def test_missing_path_lists_as_empty_in_a_transaction_too():
    from llpybis.errors import ServerError

    class Missing(FakeTransaction):
        def execute_operation(self, *args, **kwargs):
            raise ServerError("executeOperation failed: java.nio.file.NoSuchFileException: /x")

    afs = client(key="isk", transaction=Missing())
    afs._session = _NoHttp()
    assert afs.list("O", "/x") == []


@pytest.mark.parametrize(
    "method,verb",
    [("list", "GET"), ("hash", "GET"), ("read", "POST"), ("write", "POST"),
     ("copy", "POST"), ("delete", "DELETE")],
)
def test_each_operation_uses_the_verb_the_server_accepts(method: str, verb: str):
    """The server answers "Invalid HTTP method" for anything else."""
    assert AfsClient.VERBS[method] == verb


def test_free_space_has_the_same_shape_on_both_routes():
    from llpybis.afs.client import _free_space

    direct = {"id": "1", "error": None,
              "result": ["ch.ethz.sis.afsapi.dto.FreeSpace", {"total": 10, "free": 4}]}
    assert _free_space(direct) == {"total": 10, "free": 4}
    assert _free_space({"total": 10, "free": 4}) == {"total": 10, "free": 4}


def test_chunks_fall_back_to_a_byte_list_on_servers_before_bis_2036():
    """Older coordinators decode chunks only from a JSON list of byte values."""
    from llpybis.errors import ServerError

    class OldServer(FakeTransaction):
        def execute_operation(self, participant, method, params, as_objects=True):
            self.calls.append((participant, method, params, as_objects))
            if isinstance(params[0], str):
                raise ServerError(
                    "executeOperation failed: Illegal type for operationArgument of encoded "
                    "chunks: class java.lang.String"
                )
            return None

    transaction = OldServer()
    afs = client(key="isk", transaction=transaction)
    afs._session = _NoHttp()
    afs.write("O", "/a", b"xy")
    afs.write("O", "/b", b"z")

    kinds = [type(c[2][0]).__name__ for c in transaction.calls]
    # string refused once, then the list — and the list is remembered for the next write
    assert kinds == ["str", "list", "list"]
    assert decode_chunks(bytes(transaction.calls[1][2][0]))[0]["data"] == b"xy"


def test_a_call_without_chunks_does_not_settle_the_encoding():
    """A list/create before the first write succeeds whatever the encoding, so it must not
    pin base64 — on an older server every later write would then be refused outright."""
    from llpybis.errors import ServerError

    class OldServer(FakeTransaction):
        def execute_operation(self, participant, method, params, as_objects=True):
            self.calls.append((participant, method, params, as_objects))
            if method == "write" and isinstance(params[0], str):
                raise ServerError(
                    "executeOperation failed: Illegal type for operationArgument of encoded "
                    "chunks: class java.lang.String"
                )
            return None

    transaction = OldServer()
    afs = client(key="isk", transaction=transaction)
    afs._session = _NoHttp()
    afs.create("O", "/dir", is_directory=True)
    afs.write("O", "/a", b"xy")

    writes = [type(c[2][0]).__name__ for c in transaction.calls if c[1] == "write"]
    assert writes == ["str", "list"]
    assert afs._chunks_encoding == afs._CHUNKS_AS_BYTE_LIST


def test_transactional_writes_fit_a_1mb_proxy_body_and_do_not_overlap():
    """Inside a transaction every request must fit nginx's default 1 MB body limit.

    The relayed request carries the chunk as base64 inside JSON, so a large file
    must be split even once the server is known to accept base64; and the
    pieces must tile the data exactly, whatever chunk size each one was cut at.
    """
    import base64

    afs, transaction = in_transaction()
    data = bytes(range(256)) * (3 * 1024 * 1024 // 256 + 7)  # just over 3 MB
    afs.write("O", "/big.bin", data)
    afs.write("O", "/second.bin", data[:10])  # base64 already settled

    first = [call for call in transaction.calls if decode_chunks(
        base64.urlsafe_b64decode(call[2][0] + "=" * (-len(call[2][0]) % 4)))[0]["source"] == "/big.bin"]
    assert len(first) > 1
    rebuilt = bytearray()
    for _participant, _method, params, _as_objects in first:
        assert len(params[0]) < 1024 * 1024
        (chunk,) = decode_chunks(base64.urlsafe_b64decode(params[0] + "=" * (-len(params[0]) % 4)))
        assert chunk["offset"] == len(rebuilt)
        rebuilt += bytes(chunk["data"])
    assert bytes(rebuilt) == data


def test_an_empty_write_still_creates_the_file():
    afs, transaction = in_transaction()
    afs.write("O", "/empty", b"")
    assert len(transaction.calls) == 1
