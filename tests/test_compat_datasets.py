"""Data sets, file search, content copies and the transaction shim."""

from __future__ import annotations

import pytest

from llpybis._generated import dto
from llpybis.compat import Openbis
from llpybis.compat.datasets import Transaction
from llpybis.compat.simple_entities import CLASSES
from llpybis.errors import LLPybisError
from llpybis.serialization import serialize


def test_search_files_targets_the_dss_not_afs():
    """pybis's search_files is a DSS call; AFS content is listed with o.afs.list()."""
    client = Openbis.__new__(Openbis)
    sent: dict = {}

    class _Dss:
        def searchFiles(self, criteria, options):
            sent["criteria"] = criteria
            return []

    client.dss = _Dss()
    client.search_files("20260101-1")

    wire = serialize(sent["criteria"])
    assert wire["@type"].startswith("dss.dto.datasetfile.search")
    (dataset,) = wire["criteria"]
    assert dataset["criteria"][0]["fieldValue"]["value"] == "20260101-1"


def test_container_dataset_rejects_files():
    client = Openbis.__new__(Openbis)
    with pytest.raises(LLPybisError, match="CONTAINER"):
        client.new_dataset(type="RAW_DATA", kind="CONTAINER", file="/tmp/x")


def test_git_data_set_needs_an_owner():
    client = Openbis.__new__(Openbis)
    with pytest.raises(LLPybisError, match="sample or an experiment"):
        client.new_git_data_set("T", "/p", "abc", "repo", "DMS")


def test_attachment_content_is_base64():
    import base64

    client = Openbis.__new__(Openbis)
    creation = client.new_attachment("a.txt", b"hello", title="T")
    assert bytes(creation.getContent()) == base64.b64encode(b"hello")
    assert creation.getFileName() == "a.txt"
    assert creation.getTitle() == "T"


# -- navigations --------------------------------------------------------------


def test_navigations_are_installed_from_the_registry():
    expected = {
        "tag": {"get_samples", "get_experiments", "get_owner"},
        "person": {"get_roles", "get_groups"},
        "group": {"get_persons", "get_roles"},
        "vocabulary": {"get_terms"},
    }
    for singular, methods in expected.items():
        cls = CLASSES[singular]
        for method in methods:
            assert hasattr(cls, method), f"{singular}.{method}"


def test_navigation_delegates_to_the_client_getter():
    """tag.get_samples() is client.get_samples(tags=[code])."""
    calls: list[tuple] = []

    class FakeClient:
        def get_samples(self, **kwargs):
            calls.append(("get_samples", kwargs))
            return []

    tag = CLASSES["tag"](FakeClient(), data={"code": "T1", "permId": "/o/T1"})
    tag.get_samples()
    assert calls == [("get_samples", {"tags": ["/o/T1"]})]


def test_every_navigation_names_a_real_getter():
    """A navigation delegates to a client getter, so it must exist on the installed facade."""
    expected = {
        "tag": {"get_samples": "get_samples", "get_experiments": "get_experiments",
                "get_owner": "get_person"},
        "person": {"get_roles": "get_role_assignments", "get_groups": "get_groups"},
        "group": {"get_persons": "get_persons", "get_roles": "get_role_assignments"},
        "vocabulary": {"get_terms": "get_terms"},
    }
    for singular, methods in expected.items():
        cls = CLASSES[singular]
        for method, getter in methods.items():
            assert hasattr(cls, method), f"{singular}.{method}"
            assert hasattr(Openbis, getter), f"{singular}.{method} -> {getter}"


# -- the transaction shim -----------------------------------------------------


class FakeTransactionClient:
    """Records whether the entities were committed inside a transaction."""

    def __init__(self) -> None:
        self.entered = False
        self.saved: list[str] = []

    def transaction(self):
        client = self

        class _Ctx:
            def __enter__(self):
                client.entered = True
                return self

            def __exit__(self, *exc):
                return None

        return _Ctx()


class FakeEntity:
    def __init__(self, name: str, client: FakeTransactionClient) -> None:
        self.name = name
        self._client = client

    def is_marked_to_be_deleted(self) -> bool:
        return False

    def save(self) -> None:
        self._client.saved.append(self.name)


def test_transaction_shim_commits_inside_a_real_transaction():
    """pybis batches with no atomicity; here the same API gets a real two-phase commit."""
    client = FakeTransactionClient()
    transaction = Transaction(client)
    transaction.add(FakeEntity("a", client))
    transaction.add(FakeEntity("b", client))
    transaction.commit()

    assert client.entered is True
    assert client.saved == ["a", "b"]


def test_empty_transaction_does_nothing():
    client = FakeTransactionClient()
    Transaction(client).commit()
    assert client.entered is False


def test_transaction_accepts_entities_up_front():
    client = FakeTransactionClient()
    Transaction(client, FakeEntity("a", client)).commit()
    assert client.saved == ["a"]


def test_out_of_scope_methods_exist_and_explain():
    client = Openbis.__new__(Openbis)
    with pytest.raises(NotImplementedError, match="spreadsheet"):
        client.new_spreadsheet()
