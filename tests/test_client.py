"""Client wiring: session handling, call routing and two-phase commit."""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis.client import Openbis
from llpybis.errors import NotLoggedIn, TransactionError
from llpybis.transport import AS_PATH, TRANSACTION_COORDINATOR_PATH


class FakeTransport:
    """Records calls and replays canned results instead of hitting a server."""

    def __init__(self, base_url: str = "https://openbis.test", **_: object) -> None:
        self.base_url = base_url
        self.calls: list[tuple[str, str, list]] = []
        self.results: dict[str, object] = {}

    def call(self, path, method, params, as_objects=True):
        self.calls.append((path, method, params))
        return self.results.get(method)

    def url_for(self, path):
        return self.base_url + path


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("llpybis.client.Transport", FakeTransport)
    return Openbis("https://openbis.test")


def test_login_stores_token(client):
    client.transport.results["login"] = "admin-123"
    assert client.login("admin", "pw") == "admin-123"
    assert client.token == "admin-123"
    assert client.transport.calls[0][:2] == (AS_PATH, "login")


def test_call_without_login_is_refused(client):
    with pytest.raises(NotLoggedIn):
        client.v3.searchSamples(dto.SampleSearchCriteria(), dto.SampleFetchOptions())


def test_generated_method_injects_session_token(client):
    client.token = "tok"
    criteria = dto.SampleSearchCriteria()
    client.v3.searchSamples(criteria, dto.SampleFetchOptions())
    path, method, params = client.transport.calls[-1]
    assert (path, method) == (AS_PATH, "searchSamples")
    assert params[0] == "tok"
    assert params[1] is criteria


def test_transaction_requires_interactive_session_key(client):
    client.token = "tok"
    with pytest.raises(TransactionError, match="interactive session key"):
        client.transaction()


def test_transaction_begins_and_commits(client):
    client.token = "tok"
    client.set_interactive_session_key("isk")
    with client.transaction() as tx:
        assert client.current_transaction is tx
    methods = [m for _, m, _ in client.transport.calls]
    assert methods == ["beginTransaction", "commitTransaction"]
    assert client.current_transaction is None


def test_transaction_rolls_back_on_error(client):
    client.token = "tok"
    client.set_interactive_session_key("isk")
    with pytest.raises(RuntimeError):
        with client.transaction():
            raise RuntimeError("boom")
    methods = [m for _, m, _ in client.transport.calls]
    assert methods == ["beginTransaction", "rollbackTransaction"]
    assert client.current_transaction is None


def test_calls_inside_transaction_are_tunnelled(client):
    """The whole point of 2PC: ordinary calls must go through executeOperation."""
    client.token = "tok"
    client.set_interactive_session_key("isk")
    with client.transaction() as tx:
        client.v3.createSamples([dto.SampleCreation(code="S1")])

    path, method, params = client.transport.calls[1]
    assert path == TRANSACTION_COORDINATOR_PATH
    assert method == "executeOperation"
    transaction_id, token, key, participant, inner_method, inner_params = params
    assert transaction_id == tx.transaction_id
    assert (token, key, participant) == ("tok", "isk", "application-server")
    assert inner_method == "createSamples"
    assert inner_params[0] == "tok"


def test_nested_transaction_is_refused(client):
    client.token = "tok"
    client.set_interactive_session_key("isk")
    with client.transaction():
        with pytest.raises(TransactionError, match="already open"):
            client.transaction()
